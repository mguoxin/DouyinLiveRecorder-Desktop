"""P2 直播封面链路：解析字段、缓存区分、地址更新、历史快照（不访问网络）。"""
from __future__ import annotations

import time
from pathlib import Path

from dlrecorder.application.cover_service import (
    KIND_AVATAR,
    KIND_COVER,
    CoverService,
)
from dlrecorder.douyin import parser as parser_mod
from dlrecorder.douyin.engine import douyin as engine
from dlrecorder.douyin.parser import ParseDetail
from dlrecorder.domain.states import ParseResult, RoomState


JPEG = b"\xff\xd8\xff\xe0" + b"cover-test-image-bytes" * 4


def _wait(predicate, timeout=4.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


def test_engine_snapshot_keeps_cover_and_avatar_separate(monkeypatch):
    def fake_fetch(web_rid, **kwargs):
        if web_rid == "live":
            return {
                "status": "2",
                "anchor_name": "主播",
                "title": "直播标题",
                "anchor_avatar_url": "https://cdn.example/avatar.jpg",
                "cover": {"url_list": ["https://cdn.example/live-cover.jpg"]},
                "stream_url": {"flv_pull_url": {"FULL_HD1": "https://cdn.example/a.flv"}},
            }
        return {
            "status": 4,
            "anchor_name": "主播",
            "title": "离线标题",
            "anchor_avatar_url": "https://cdn.example/avatar.jpg",
            "cover": {"url_list": ["https://cdn.example/stale-cover.jpg"]},
        }

    monkeypatch.setattr(engine, "fetch_room_data", fake_fetch)
    monkeypatch.setattr(
        engine, "_select_stream_async", lambda *a, **k: _async_value(("https://cdn.example/a.flv", None, "OD"))
    )
    live = engine.parse_room_snapshot("live")
    assert live.status == 2
    assert live.cover_url == "https://cdn.example/live-cover.jpg"
    assert live.avatar_url == "https://cdn.example/avatar.jpg"
    assert live.title == "直播标题"

    offline = engine.parse_room_snapshot("offline")
    assert offline.status == 4
    assert offline.cover_url == ""  # 未开播不携带旧封面
    assert offline.avatar_url == "https://cdn.example/avatar.jpg"


async def _async_value(value):
    return value


def test_fetch_room_data_injects_user_avatar_and_keeps_room_cover(monkeypatch):
    payload = {
        "data": {
            "data": [
                {
                    "status": 2,
                    "title": "房间标题",
                    "cover": {"url_list": ["https://cdn.example/real-cover.jpg"]},
                }
            ],
            "user": {
                "nickname": "昵称",
                "avatar_thumb": {"url_list": ["https://cdn.example/user-avatar.jpg"]},
            },
            "title": "外层标题",
        }
    }

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, headers=None):
            class R:
                status_code = 200
                text = __import__("json").dumps(payload, ensure_ascii=False)

            return R()

    monkeypatch.setattr(engine.httpx, "AsyncClient", lambda **kwargs: FakeClient())
    room = engine.fetch_room_data("123")
    assert room["anchor_name"] == "昵称"
    assert room["title"] == "房间标题"
    assert room["anchor_avatar_url"] == "https://cdn.example/user-avatar.jpg"
    assert engine.extract_room_cover_url(room) == "https://cdn.example/real-cover.jpg"
    assert engine.extract_room_avatar_url(room) == "https://cdn.example/user-avatar.jpg"


def test_parse_detail_contract_preserves_optional_media_fields():
    from dlrecorder.douyin.contracts import validate_parse_detail

    detail = ParseDetail(
        ParseResult.SUCCESS,
        2,
        "https://cdn.example/live.flv",
        "主播",
        "标题",
        "https://cdn.example/cover.jpg",
        "https://cdn.example/avatar.jpg",
    )
    validated = validate_parse_detail(detail, "123")
    assert validated.title == "标题"
    assert validated.cover_url == "https://cdn.example/cover.jpg"
    assert validated.avatar_url == "https://cdn.example/avatar.jpg"


def test_room_state_tracks_live_detected_at_and_clears_cover_on_offline():
    state = RoomState()
    state.update(ParseResult.SUCCESS, 2)
    first = state.live_detected_at
    assert first is not None
    time.sleep(0.005)
    state.update(ParseResult.SUCCESS, 2)
    assert state.live_detected_at == first  # 连续开播不重置首次确认时间
    state.cover_url = "https://cdn.example/cover.jpg"
    state.update(ParseResult.SUCCESS, 4)
    assert state.live_detected_at is None
    assert state.cover_url == ""


def test_cover_service_downloads_caches_updates_and_clears(tmp_path: Path, qt_app):
    calls: list[str] = []

    def fetcher(url: str, timeout: float) -> bytes:
        calls.append(url)
        return JPEG + url.encode()

    svc = CoverService(tmp_path, fetcher=fetcher, timeout_s=0.5, retries=0)
    events: list[tuple[str, int]] = []
    svc.cover_changed.connect(lambda kind, rid: events.append((kind, rid)))
    try:
        svc.set_room_media(
            7,
            is_live=True,
            cover_url="https://cdn.example/cover1.jpg",
            avatar_url="https://cdn.example/avatar.jpg",
        )
        assert _wait(lambda: svc.current_path(KIND_COVER, 7) and svc.current_path(KIND_AVATAR, 7))
        cover1 = svc.current_path(KIND_COVER, 7)
        assert cover1 != svc.current_path(KIND_AVATAR, 7)  # 封面/头像目录隔离
        assert Path(cover1).is_relative_to(tmp_path / "cache" / "covers" / "live" / "7")
        assert "avatar" in svc.current_path(KIND_AVATAR, 7)

        # 同一 URL 不重复下载
        n = len(calls)
        svc.set_room_media(7, is_live=True, cover_url="https://cdn.example/cover1.jpg")
        time.sleep(0.05)
        assert len(calls) == n

        # URL 变化 -> 新文件、新路径、更新当前封面
        svc.set_room_media(7, is_live=True, cover_url="https://cdn.example/cover2.jpg")
        assert _wait(lambda: svc.current_path(KIND_COVER, 7) not in ("", cover1))
        cover2 = svc.current_path(KIND_COVER, 7)
        assert cover2 != cover1
        assert Path(cover2).read_bytes().endswith(b"cover2.jpg")

        # 未开播 -> 清除直播封面，头像仍保留，不用头像冒充封面
        svc.set_room_media(7, is_live=False, cover_url="https://cdn.example/cover2.jpg")
        assert svc.current_path(KIND_COVER, 7) == ""
        assert svc.current_path(KIND_AVATAR, 7) != ""

        # 历史封面快照：录制开始时复制当前封面，之后离线也不影响历史文件
        svc.set_room_media(7, is_live=True, cover_url="https://cdn.example/cover1.jpg")
        assert _wait(lambda: bool(svc.current_path(KIND_COVER, 7)))
        svc.snapshot_for_recording(101, 7)
        assert _wait(lambda: bool(svc.history_path(101)))
        history = Path(svc.history_path(101))
        assert history.parent.name == "recordings" and history.name == "101.jpg"
        svc.set_room_media(7, is_live=False, cover_url="")
        assert Path(svc.history_path(101)).is_file()
        assert svc.history_path(999) == ""
    finally:
        svc.shutdown()


def test_cover_service_failure_does_not_create_fake_cover(tmp_path: Path, qt_app):
    def fetcher(url, timeout):
        raise OSError("offline")

    svc = CoverService(tmp_path, fetcher=fetcher, timeout_s=0.2, retries=1)
    try:
        svc.set_room_media(1, is_live=True, cover_url="https://cdn.example/bad.jpg")
        time.sleep(0.6)
        assert svc.current_path(KIND_COVER, 1) == ""
        svc.snapshot_for_recording(1, 1)
        time.sleep(0.2)
        assert svc.history_path(1) == ""
    finally:
        svc.shutdown()


def test_real_paragraph_parser_extracts_page_cover():
    """公开页回退解析路径同样保留封面/头像字段（离线合成样本）。"""
    room = {
        "web_rid": "123",
        "roomId": "456",
        "status": 2,
        "title": "页面标题",
        "cover": {"url_list": ["https://cdn.example/page-cover.jpg"]},
        "owner": {
            "nickname": "页面主播",
            "avatar_thumb": {"url_list": ["https://cdn.example/page-avatar.jpg"]},
        },
        "stream_url": {"flv_pull_url": {"FULL_HD1": "https://cdn.example/page.flv"}},
    }
    snap = parser_mod.validate_room(room, "123")
    assert snap.title == "页面标题"
    assert engine.extract_room_cover_url(room) == "https://cdn.example/page-cover.jpg"
    assert engine.extract_room_avatar_url(room) == "https://cdn.example/page-avatar.jpg"