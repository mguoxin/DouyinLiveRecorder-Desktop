"""监控服务：GUI 与核心业务之间的协调层。

职责：
- 持有 rooms 集合、数据库、解析器、异步工作线程。
- 提供房间增删查与监控启停接口。
- 将核心层信号转发为应用层信号，供 GUI 连接。
- 程序退出时清理所有任务。
"""
from __future__ import annotations

import logging
import sqlite3
import time
from typing import Optional

from PySide6.QtCore import QObject, Signal

from ..core.task_manager import MonitorWorker, WorkerShutdownReport, snapshot_state
from ..domain.models import (
    Room,
    extract_user_sec_uid,
    is_user_profile_input,
    validate_display_name,
    validate_web_rid,
)
from ..douyin.entry_resolver import EntryResolver, EntryResult
from ..douyin.parser import DouyinParser
from ..douyin.profile import (
    UserProfile,
    construct_live_url,
    describe_kind,
)
from ..infrastructure.db import Database

logger = logging.getLogger(__name__)


class MonitorService(QObject):
    """监控业务协调服务。"""

    # 应用层信号
    room_added = Signal(int, str, str)        # room_id, web_rid, display_name
    room_updated = Signal(int, str, str)      # room_id, web_rid, display_name
    room_removed = Signal(int)                # room_id
    room_state_updated = Signal(int, dict)    # room_id, state_snapshot
    task_error = Signal(int, str)             # room_id, error_msg
    task_stopped = Signal(int)                # room_id

    def __init__(
        self,
        db: Database,
        parser: DouyinParser,
        monitor_interval_s: float = 120.0,
        parent: Optional[QObject] = None,
        *,
        auto_start_monitors: bool = False,
        default_auto_monitor: bool = True,
        default_auto_record: bool = True,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._parser = parser
        self._interval = monitor_interval_s
        self._auto_start_monitors = bool(auto_start_monitors)
        self._default_auto_monitor = bool(default_auto_monitor)
        self._default_auto_record = bool(default_auto_record)
        self._rooms: dict[int, Room] = {}
        self._shutdown_report: Optional[WorkerShutdownReport] = None
        self._worker = MonitorWorker(self)
        # 连接核心信号转发
        self._worker.room_state_updated.connect(self.room_state_updated)
        self._worker.room_meta_updated.connect(self._on_room_meta_updated)
        self._worker.task_error.connect(self.task_error)
        self._worker.task_stopped.connect(self.task_stopped)
        self._entry_resolver = EntryResolver(
            expand=getattr(self._parser, "expand_short_link", None),
            resolve_profile=getattr(self._parser, "resolve_user_profile_detail", None),
            probe_room=getattr(self._parser, "probe_room", None),
            lookup_identifier=getattr(self._parser, "resolve_user_by_identifier", None),
            fetch_page=getattr(self._parser, "fetch_page", None),
        )
        self._worker.start()

    def load_rooms(self) -> None:
        """从数据库加载房间列表及主播级偏好。"""
        prefs = self._db.list_room_preferences()
        for room in self._db.list_rooms():
            pref = prefs.get(room.id)
            if pref is not None:
                room.auto_monitor = bool(pref["auto_monitor"])
                room.auto_record = bool(pref["auto_record"])
                room.monitor_paused = bool(pref["monitor_paused"])
            self._rooms[room.id] = room

    def get_rooms(self) -> list[Room]:
        return list(self._rooms.values())

    @property
    def monitor_interval_s(self) -> float:
        return self._interval

    def set_monitor_interval(self, interval_s: float) -> None:
        """修改监控间隔；运行中的监控任务会在当前休眠周期内按新间隔生效。"""
        value = float(interval_s)
        if value <= 0:
            raise ValueError("监控间隔必须大于 0")
        self._interval = value
        logger.info("监控间隔已更新: %s 秒（运行中任务自动按新间隔调度）", value)

    def get_room(self, room_id: int) -> Optional[Room]:
        return self._rooms.get(room_id)

    def resolve_input(self, value: str) -> tuple[Optional[UserProfile], str]:
        """把用户输入解析为公开资料快照，返回 ``(profile, 错误信息)``。

        - 直播间 ID / 直播间链接：直接返回只含 ``web_rid`` 的快照（不联网）；
        - 用户主页链接：匿名优先解析昵称/抖音号/room_id/直播状态；
        - 未取得可监控抖音号时返回可读原因，**不会**把未开播或风控判定为链接无效。
        """
        text = (value or "").strip()
        if not text:
            return None, "直播间 ID 不能为空"
        try:
            rid = validate_web_rid(text)
        except ValueError as room_error:
            if not is_user_profile_input(text):
                return None, str(room_error)
        else:
            return (
                UserProfile(
                    sec_uid="",
                    unique_id=rid,
                    web_rid=rid,
                    live_url=construct_live_url(rid),
                ),
                "",
            )
        resolver = getattr(self._parser, "resolve_user_profile_detail", None)
        if resolver is None:
            # 旧解析器只提供 resolve_user_profile：构造最小快照保持兼容。
            legacy = getattr(self._parser, "resolve_user_profile", None)
            if legacy is None:
                return None, "当前解析器不支持用户主页解析"
            try:
                unique_id = legacy(text)
            except NotImplementedError:
                return None, "当前解析器不支持用户主页解析"
            except ValueError as e:
                return None, str(e)
            except Exception as e:  # noqa: BLE001
                logger.exception("用户主页解析失败")
                return None, f"用户主页解析失败：{e}"
            try:
                rid = validate_web_rid(unique_id)
            except ValueError:
                return None, f"用户主页解析失败：抖音号格式异常（{unique_id!r}）"
            return (
                UserProfile(
                    sec_uid=extract_user_sec_uid(text) or "",
                    unique_id=rid,
                    web_rid=rid,
                    live_url=construct_live_url(rid),
                    source="legacy_resolver",
                ),
                "",
            )
        try:
            profile = resolver(text)
        except NotImplementedError:
            return None, "当前解析器不支持用户主页解析"
        except ValueError as e:
            return None, str(e)
        except Exception as e:  # noqa: BLE001 - 解析失败不应中断界面
            logger.exception("用户主页解析失败")
            return None, f"用户主页解析失败：{e}"
        if not profile.web_rid:
            reason = describe_kind(profile.kind)
            return None, (
                "已识别主播主页（昵称={}，sec_uid={}），但未能取得可监控的抖音号"
                "（unique_id/short_id）。原因：{}。"
                "主播未开播不代表主页无效；可稍后重试，"
                "或在设置中配置 Cookie 作为可选增强。".format(
                    profile.nickname or "未取得",
                    profile.sec_uid,
                    reason,
                )
            )
        return profile, ""

    def resolve_entry(self, value: str) -> EntryResult:
        """统一识别任意抖音入口（可在后台线程调用，不触碰 Qt 控件）。"""
        return self._entry_resolver.resolve(value)

    def find_duplicate(
        self, web_rid: str, sec_uid: str = ""
    ) -> Optional[int]:
        """查找已存在的同一主播/直播间，返回 room_id；不存在返回 None。"""
        rid = (web_rid or "").strip()
        sec = (sec_uid or "").strip()
        for room in self._rooms.values():
            if rid and room.web_rid == rid:
                return room.id
            if sec and room.anchor_id == sec:
                return room.id
        return None

    def resolve_web_rid(self, value: str) -> tuple[Optional[str], str]:
        """把用户输入解析为直播间标识，返回 ``(web_rid, 错误信息)``。

        用户主页会先解析为抖音号（unique_id / short_id），绝不把 sec_uid 当房间号。
        """
        profile, error = self.resolve_input(value)
        if profile is None:
            return None, error
        return profile.web_rid, ""

    def add_room(
        self,
        web_rid: str,
        display_name: str = "",
        *,
        sec_uid: str = "",
        nickname: str = "",
    ) -> Optional[int]:
        """添加房间并持久化。返回 room_id，失败返回 None。

        ``sec_uid`` 与 ``nickname`` 独立保存；显示名称未填写时使用公开昵称，
        昵称也未取得时使用带标记的备用名称（不会猜测昵称）。
        """
        rid = (web_rid or "").strip()
        if is_user_profile_input(rid):
            profile, error = self.resolve_input(rid)
            if profile is None:
                logger.warning("添加房间参数非法: %s", error)
                return None
            rid = profile.web_rid
            sec_uid = sec_uid or profile.sec_uid
            nickname = nickname or profile.nickname
        try:
            rid = validate_web_rid(rid)
            name = validate_display_name(display_name)
            if not name:
                fallback = nickname or (
                    f"未识别昵称_{sec_uid[-6:]}" if sec_uid else ""
                )
                name = validate_display_name(fallback)
            nickname = validate_display_name(nickname)
        except ValueError as e:
            logger.warning("添加房间参数非法: %s", e)
            return None
        try:
            room_id = self._db.add_room(rid, name, anchor_id=sec_uid, nickname=nickname)
        except sqlite3.IntegrityError:
            logger.warning("添加房间失败：直播间 ID 已存在 web_rid=%s", rid)
            return None
        except Exception as e:  # noqa: BLE001
            logger.exception("添加房间失败")
            return None
        room = Room(
            id=room_id,
            web_rid=rid,
            display_name=name,
            anchor_id=sec_uid,
            nickname=nickname,
            auto_monitor=self._default_auto_monitor,
            auto_record=self._default_auto_record,
            monitor_paused=False,
        )
        try:
            self._db.set_room_preference(
                room_id,
                auto_monitor=room.auto_monitor,
                auto_record=room.auto_record,
                monitor_paused=False,
            )
        except Exception:  # noqa: BLE001 - 偏好写入失败不阻断添加主播
            logger.exception("写入主播偏好失败 room_id=%s", room_id)
        self._rooms[room_id] = room
        if (
            self._auto_start_monitors
            and room.auto_monitor
            and not room.monitor_paused
        ):
            logger.info(
                "新增主播自动进入监控 room_id=%s web_rid=%s 自动录制=%s",
                room_id,
                rid,
                room.auto_record,
            )
            self.start_monitor(room_id, persist=False)
        self.room_added.emit(room_id, rid, name)
        return room_id

    def _on_room_meta_updated(self, room_id: int, anchor_name: str) -> None:
        """直播接口返回新昵称时更新持久化昵称（不覆盖用户自定义显示名称）。"""
        name = (anchor_name or "").strip()
        room = self._rooms.get(room_id)
        if not name or room is None or room.nickname == name:
            return
        old_nickname = room.nickname
        new_display = room.display_name
        if (
            not new_display
            or new_display == old_nickname
            or new_display.startswith("未识别昵称_")
        ):
            # 显示名称为空、仍是旧昵称或仍是自动备用名称时同步为新昵称；
            # 用户自定义名称保持不变。
            new_display = name
        try:
            self._db.update_room(
                room_id,
                display_name=new_display if new_display != room.display_name else None,
                nickname=name,
            )
        except Exception:  # noqa: BLE001 - 昵称更新失败不影响监控
            logger.exception("更新主播昵称失败 room_id=%s", room_id)
            return
        room.nickname = name
        room.display_name = new_display
        logger.info(
            "主播昵称已更新 room_id=%s 旧=%s 新=%s", room_id, old_nickname or "-", name
        )
        self.room_updated.emit(room_id, room.web_rid, new_display)

    def update_room(
        self,
        room_id: int,
        *,
        web_rid: Optional[str] = None,
        display_name: Optional[str] = None,
    ) -> tuple[bool, str]:
        """更新房间信息，返回 (是否成功, 错误信息)。

        监控中的房间不允许修改 web_rid；显示名称可随时修改。
        """
        room = self._rooms.get(room_id)
        if room is None:
            return False, "房间不存在"
        new_rid = room.web_rid
        if web_rid is not None:
            raw = (web_rid or "").strip()
            if not raw:
                return False, "直播间 ID 不能为空"
            if self.is_monitoring(room_id) and raw != room.web_rid:
                return False, "监控中不能修改直播间 ID，请先停止监控"
            new_rid, error = self.resolve_web_rid(raw)
            if new_rid is None:
                return False, error
        try:
            new_name = (
                validate_display_name(display_name)
                if display_name is not None
                else room.display_name
            )
        except ValueError as e:
            return False, str(e)

        rid_changed = new_rid != room.web_rid
        if rid_changed and self.is_monitoring(room_id):
            return False, "监控中不能修改直播间 ID，请先停止监控"

        try:
            self._db.update_room(
                room_id,
                web_rid=new_rid if rid_changed else None,
                display_name=new_name if new_name != room.display_name else None,
            )
        except sqlite3.IntegrityError:
            return False, "直播间 ID 已存在"
        except KeyError:
            return False, "房间不存在"
        except Exception as e:  # noqa: BLE001
            logger.exception("更新房间失败 room_id=%s", room_id)
            return False, str(e)

        room.web_rid = new_rid
        room.display_name = new_name
        self.room_updated.emit(room_id, new_rid, new_name)
        return True, ""

    def get_stream_url(self, room_id: int) -> Optional[str]:
        """返回房间最近一次成功解析到的直播流地址（仅内存）。"""
        room = self._rooms.get(room_id)
        return room.state.last_stream_url if room is not None else None

    def remove_room(self, room_id: int) -> None:
        """停止监控并删除房间。"""
        self.stop_monitor(room_id)
        self._db.delete_room(room_id)
        self._rooms.pop(room_id, None)
        self.room_removed.emit(room_id)

    def set_default_auto_monitor(self, enabled: bool) -> None:
        """全局默认：仅影响之后新增的主播，不覆盖已有主播偏好。"""
        self._default_auto_monitor = bool(enabled)

    def set_default_auto_record(self, enabled: bool) -> None:
        self._default_auto_record = bool(enabled)

    def auto_monitor_room_ids(self) -> list[int]:
        """应自动恢复监控的房间：开启自动监控且未被用户暂停。"""
        result: list[int] = []
        for room in self._rooms.values():
            if (
                room.id is not None
                and room.auto_monitor
                and not room.monitor_paused
            ):
                result.append(int(room.id))
        return result

    def set_room_auto_monitor(self, room_id: int, enabled: bool) -> bool:
        room = self._rooms.get(room_id)
        if room is None:
            return False
        enabled = bool(enabled)
        room.auto_monitor = enabled
        room.monitor_paused = not enabled
        self._db.set_room_preference(
            room_id,
            auto_monitor=enabled,
            monitor_paused=not enabled,
        )
        if enabled:
            self.start_monitor(room_id, persist=False)
        else:
            self.stop_monitor(room_id, persist_pause=False)
        logger.info(
            "主播自动监控已%s room_id=%s", "开启" if enabled else "关闭", room_id
        )
        return True

    def set_room_auto_record(self, room_id: int, enabled: bool) -> bool:
        room = self._rooms.get(room_id)
        if room is None:
            return False
        enabled = bool(enabled)
        room.auto_record = enabled
        self._db.set_room_preference(room_id, auto_record=enabled)
        logger.info(
            "主播自动录制已%s room_id=%s", "开启" if enabled else "关闭", room_id
        )
        return True

    def start_monitor(self, room_id: int, *, persist: bool = True) -> None:
        room = self._rooms.get(room_id)
        if room is None:
            return
        if persist:
            changed = room.monitor_paused or not room.auto_monitor
            room.monitor_paused = False
            room.auto_monitor = True
            if changed:
                self._db.set_room_preference(
                    room_id, auto_monitor=True, monitor_paused=False
                )
        # Session 由事件循环在线程内创建并绑定到唯一任务，避免快速启停产生孤立记录。
        self._worker.start_monitor(
            room,
            self._parser,
            self._interval,
            session_starter=self._db.start_session,
            session_ender=self._db.end_session,
            interval_provider=lambda: self._interval,
        )

    def stop_monitor(self, room_id: int, *, persist_pause: bool = True) -> None:
        room = self._rooms.get(room_id)
        if persist_pause and room is not None and not room.monitor_paused:
            room.monitor_paused = True
            try:
                self._db.set_room_preference(room_id, monitor_paused=True)
            except Exception:  # noqa: BLE001
                logger.exception("持久化暂停状态失败 room_id=%s", room_id)
        # 停止请求必须始终进入事件循环，不能因任务尚未注册而被丢弃。
        self._worker.stop_monitor(room_id)

    def is_monitoring(self, room_id: int) -> bool:
        return self._worker.is_running(room_id)

    def get_session_id(self, room_id: int) -> Optional[int]:
        """返回房间当前（或最近）监控 Session ID，供录制记录关联。"""
        return self._worker.current_session_id(room_id)

    def shutdown(self) -> WorkerShutdownReport:
        """停止所有任务并关闭工作线程；仅在确认工作线程退出后关闭数据库。

        后台线程仍存活时关闭连接会让其写入失效，因此这种情况下保留连接并输出
        critical 日志，由进程终止回收。
        """
        started = time.monotonic()
        if self._shutdown_report is not None:
            return self._shutdown_report
        for room_id in list(self._rooms.keys()):
            self._worker.stop_monitor(room_id)
        logger.info("已请求停止全部监控 room_count=%s", len(self._rooms))
        report = self._worker.shutdown()
        self._shutdown_report = report
        if report.worker_exited:
            self._db.close()
            logger.info(
                "监控服务已停止并关闭数据库 耗时=%.2fs", time.monotonic() - started
            )
        else:
            logger.critical(
                "工作线程未在超时内退出，保留数据库连接："
                "http_completed=%s outstanding=%s running=%s grace_exhausted=%s",
                report.http.completed,
                report.http.outstanding,
                report.http.running,
                report.http.grace_exhausted,
            )
        return report
