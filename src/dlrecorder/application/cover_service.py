"""直播封面 / 主播头像缓存与录制历史封面快照。

设计边界（与 UI2_COVER_TECH_DESIGN.md 一致）：

- 直播封面与主播头像严格分离，未开播时不展示直播封面，也绝不用头像冒充封面；
- 网络图片只在后台有界线程池下载（默认并发 2、超时 6s、失败重试 2 次），
  UI 只读取本地缓存状态，不直接访问抖音 CDN；
- 缓存路径：
    ``cache/covers/live/{room_id}/{sha1(url)[:16]}.jpg``
    ``cache/avatars/{room_id}/{sha1(url)[:16]}.jpg``
    ``covers/recordings/{recording_id}.jpg``（历史快照，录制开始时异步保存）
- 历史封面采用“以 recording_id 命名的确定性侧车文件”，不修改数据库 Schema；
  旧记录没有文件时由 UI 统一显示占位。
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)

KIND_COVER = "cover"
KIND_AVATAR = "avatar"
MAX_IMAGE_BYTES = 8 * 1024 * 1024
DEFAULT_TIMEOUT_S = 6.0
DEFAULT_RETRIES = 2
MAX_CACHE_FILES = 400
MAX_CACHE_BYTES = 120 * 1024 * 1024
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
REFERER = "https://live.douyin.com/"


def url_hash(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]


def looks_like_image(data: bytes) -> bool:
    if len(data) < 12:
        return False
    return (
        data.startswith(b"\xff\xd8\xff")
        or data.startswith(b"\x89PNG\r\n\x1a\n")
        or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")
    )


def _default_fetch(url: str, timeout_s: float, max_bytes: int = MAX_IMAGE_BYTES) -> bytes:
    """基础下载：不跟随到非 http(s)、限制体积，带直播站 Referer。"""
    if not url.startswith(("http://", "https://")):
        raise ValueError("不支持的图片 URL")
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Referer": REFERER,
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout_s) as response:  # noqa: S310 - 已限定协议
        status = getattr(response, "status", 200)
        if status != 200:
            raise OSError(f"HTTP {status}")
        content_type = str(response.headers.get("Content-Type") or "").lower()
        if content_type and not (
            content_type.startswith("image/") or "octet-stream" in content_type
        ):
            raise ValueError(f"非图片响应: {content_type}")
        data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("图片超过大小限制")
    if not looks_like_image(data):
        raise ValueError("响应不是有效图片")
    return data


def _atomic_write(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{threading.get_ident()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


class CoverService(QObject):
    """后台封面/头像缓存服务；线程安全，可在录制线程调用 snapshot_for_recording。"""

    # kind ("cover"/"avatar"), room_id
    cover_changed = Signal(str, int)
    # recording_id, absolute path
    recording_cover_ready = Signal(int, str)

    def __init__(
        self,
        data_dir: Path,
        *,
        max_workers: int = 2,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        retries: int = DEFAULT_RETRIES,
        fetcher: Optional[Callable[[str, float], bytes]] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        base = Path(data_dir)
        self._live_dir = base / "cache" / "covers" / "live"
        self._avatar_dir = base / "cache" / "avatars"
        self._history_dir = base / "covers" / "recordings"
        self._timeout_s = max(0.5, float(timeout_s))
        self._retries = max(0, int(retries))
        self._fetcher = fetcher or _default_fetch
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, int(max_workers)), thread_name_prefix="dlr-cover"
        )
        self._lock = threading.RLock()
        self._closed = False
        self._inflight: set[tuple[str, int, str]] = set()
        self._inflight_snapshot: set[int] = set()
        # (kind, room_id) -> (url, path)
        self._current: dict[tuple[str, int], tuple[str, str]] = {}
        self._urls: dict[tuple[str, int], str] = {}
        # url_hash -> monotonic failure time
        self._negative: dict[str, float] = {}
        self._history: dict[int, str] = {}
        self._completed = 0
        self._negative_ttl_s = 600.0

    # ------------------------------------------------------------------
    # 路径与只读查询
    # ------------------------------------------------------------------
    def live_cover_path(self, room_id: int, url: str) -> Path:
        return self._live_dir / str(int(room_id)) / f"{url_hash(url)}.jpg"

    def avatar_path(self, room_id: int, url: str) -> Path:
        return self._avatar_dir / str(int(room_id)) / f"{url_hash(url)}.jpg"

    def recording_cover_path(self, recording_id: int) -> Path:
        return self._history_dir / f"{int(recording_id)}.jpg"

    def current_path(self, kind: str, room_id: int) -> str:
        with self._lock:
            item = self._current.get((kind, int(room_id)))
        return item[1] if item and Path(item[1]).is_file() else ""

    def current_url(self, kind: str, room_id: int) -> str:
        with self._lock:
            return self._urls.get((kind, int(room_id)), "")

    def history_path(self, recording_id: int) -> str:
        """返回该录制记录的历史封面快照本地路径；不存在返回空串。"""
        if recording_id is None:
            return ""
        dest = self.recording_cover_path(int(recording_id))
        if dest.is_file():
            return str(dest)
        with self._lock:
            cached = self._history.get(int(recording_id))
        return cached if cached and Path(cached).is_file() else ""

    # ------------------------------------------------------------------
    # 房间媒体同步
    # ------------------------------------------------------------------
    def set_room_media(
        self,
        room_id: int,
        *,
        is_live: bool,
        cover_url: str = "",
        avatar_url: str = "",
    ) -> None:
        """同步一次解析得到媒体 URL；只入队有界缓存，不阻塞调用线程。"""
        room_id = int(room_id)
        cover_url = (cover_url or "").strip() if is_live else ""
        avatar_url = (avatar_url or "").strip()
        with self._lock:
            # 头像 URL 缺失时保留上次已知头像（网络抖动不清空已有头像）。
            self._urls[(KIND_AVATAR, room_id)] = avatar_url or self._urls.get(
                (KIND_AVATAR, room_id), ""
            )
            self._urls[(KIND_COVER, room_id)] = cover_url
            cover_changed = False
            if not cover_url:
                if (KIND_COVER, room_id) in self._current:
                    self._current.pop((KIND_COVER, room_id), None)
                    cover_changed = True
            avatar_changed = False

        if avatar_url:
            if self._use_or_enqueue(KIND_AVATAR, room_id, avatar_url):
                avatar_changed = True
        if cover_url:
            if self._use_or_enqueue(KIND_COVER, room_id, cover_url):
                cover_changed = True
        if cover_changed:
            self.cover_changed.emit(KIND_COVER, room_id)
        if avatar_changed:
            self.cover_changed.emit(KIND_AVATAR, room_id)

    def _use_or_enqueue(self, kind: str, room_id: int, url: str) -> bool:
        target = (
            self.live_cover_path(room_id, url)
            if kind == KIND_COVER
            else self.avatar_path(room_id, url)
        )
        now = time.monotonic()
        changed = False
        with self._lock:
            current = self._current.get((kind, room_id))
            if current and current[0] == url and Path(current[1]).is_file():
                return False
            if current and current[0] != url:
                # URL 变化时先去掉旧图，等新图就绪再显示，避免展示过期封面。
                self._current.pop((kind, room_id), None)
                changed = True
            if target.is_file():
                self._current[(kind, room_id)] = (url, str(target))
                return True
            failed_at = self._negative.get(url_hash(url), 0.0)
            if failed_at and now - failed_at < self._negative_ttl_s:
                return changed
            key = (kind, room_id, url_hash(url))
            if key in self._inflight or self._closed:
                return changed
            self._inflight.add(key)
        try:
            self._executor.submit(self._download_job, kind, room_id, url, target, key)
        except RuntimeError:
            with self._lock:
                self._inflight.discard(key)
        return changed

    def _download_job(
        self, kind: str, room_id: int, url: str, target: Path, key: tuple
    ) -> None:
        try:
            data = self._download_with_retry(url)
            if not data:
                raise ValueError("图片下载失败")
            _atomic_write(target, data)
            with self._lock:
                self._negative.pop(url_hash(url), None)
                # 仅当房间当前 URL 仍指向本次任务时才设为当前图。
                if self._urls.get((kind, room_id), "") == url:
                    self._current[(kind, room_id)] = (url, str(target))
                    notify = True
                else:
                    notify = False
            if notify:
                self.cover_changed.emit(kind, room_id)
            self._after_download()
        except Exception as exc:  # noqa: BLE001 - 网络失败只影响图片展示
            with self._lock:
                self._negative[url_hash(url)] = time.monotonic()
            logger.info("图片缓存失败 kind=%s room_id=%s: %s", kind, room_id, exc)
        finally:
            with self._lock:
                self._inflight.discard(key)

    def _download_with_retry(self, url: str) -> Optional[bytes]:
        last_error: Optional[Exception] = None
        for attempt in range(self._retries + 1):
            if self._closed:
                break
            try:
                data = self._fetcher(url, self._timeout_s)
                if not looks_like_image(data):
                    raise ValueError("无效图片内容")
                return data
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < self._retries and not self._closed:
                    time.sleep(min(1.0, 0.25 * (2**attempt)))
        if last_error is not None:
            logger.debug("图片重试后仍失败 url_hash=%s: %s", url_hash(url), last_error)
        return None

    # ------------------------------------------------------------------
    # 录制历史封面快照
    # ------------------------------------------------------------------
    def snapshot_for_recording(self, recording_id: int, room_id: int) -> None:
        """录制开始时异步保存当前直播封面快照；无线程阻塞、失败允许空快照。"""
        if recording_id is None or room_id is None:
            return
        recording_id, room_id = int(recording_id), int(room_id)
        dest = self.recording_cover_path(recording_id)
        if dest.is_file():
            with self._lock:
                self._history[recording_id] = str(dest)
            return
        with self._lock:
            if self._closed or recording_id in self._inflight_snapshot:
                return
            current = self._current.get((KIND_COVER, room_id))
            source_path = current[1] if current and Path(current[1]).is_file() else ""
            cover_url = self._urls.get((KIND_COVER, room_id), "")
            self._inflight_snapshot.add(recording_id)
        if not source_path and not cover_url:
            with self._lock:
                self._inflight_snapshot.discard(recording_id)
            return  # 无直播封面时不创建占位文件，前端统一显示占位
        try:
            self._executor.submit(
                self._snapshot_job,
                recording_id,
                source_path,
                cover_url,
                dest,
            )
        except RuntimeError:
            with self._lock:
                self._inflight_snapshot.discard(recording_id)

    def _snapshot_job(
        self,
        recording_id: int,
        source_path: str,
        cover_url: str,
        dest: Path,
    ) -> None:
        try:
            data: Optional[bytes] = None
            if source_path and Path(source_path).is_file():
                data = Path(source_path).read_bytes()
            elif cover_url:
                data = self._download_with_retry(cover_url)
            if not data or not looks_like_image(data):
                raise ValueError("没有可用的直播封面")
            _atomic_write(dest, data)
            with self._lock:
                self._history[recording_id] = str(dest)
            self.recording_cover_ready.emit(recording_id, str(dest))
        except Exception as exc:  # noqa: BLE001 - 历史封面失败不影响录制
            logger.info("历史封面快照失败 recording_id=%s: %s", recording_id, exc)
        finally:
            with self._lock:
                self._inflight_snapshot.discard(recording_id)

    # ------------------------------------------------------------------
    # 缓存治理与关闭
    # ------------------------------------------------------------------
    def _after_download(self) -> None:
        with self._lock:
            self._completed += 1
            should_cleanup = self._completed % 12 == 0
        if should_cleanup:
            try:
                self.cleanup_cache()
            except Exception:  # noqa: BLE001
                logger.debug("封面缓存清理失败", exc_info=True)

    def cleanup_cache(self) -> int:
        """有界缓存：超过文件数或容量上限时按最近访问时间淘汰最旧文件。"""
        with self._lock:
            protected = {item[1] for item in self._current.values()}
        entries: list[tuple[float, int, Path]] = []
        total_bytes = 0
        for root in (self._live_dir, self._avatar_dir):
            if not root.exists():
                continue
            for path in root.rglob("*.jpg"):
                try:
                    stat = path.stat()
                except OSError:
                    continue
                total_bytes += stat.st_size
                entries.append((stat.st_mtime, stat.st_size, path))
        if len(entries) <= MAX_CACHE_FILES and total_bytes <= MAX_CACHE_BYTES:
            return 0
        entries.sort(key=lambda item: item[0])
        removed = 0
        count = len(entries)
        for _mtime, size, path in entries:
            if count <= MAX_CACHE_FILES and total_bytes <= MAX_CACHE_BYTES:
                break
            if str(path) in protected:
                continue
            try:
                path.unlink()
                removed += 1
                count -= 1
                total_bytes -= size
            except OSError:
                continue
        return removed

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)