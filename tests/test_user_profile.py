"""抖音用户主页匿名解析回归（离线，不发起真实网络请求）。"""
from __future__ import annotations

import pytest

from dlrecorder.application.monitor_service import MonitorService
from dlrecorder.domain.models import (
    extract_user_sec_uid,
    is_user_profile_input,
    validate_web_rid,
)
from dlrecorder.douyin.adapter import DouyinParseAdapter
from dlrecorder.douyin.engine.parser import EngineDouyinParser
from dlrecorder.douyin.parser import DouyinParser
from dlrecorder.douyin.profile import (
    KIND_API_ERROR,
    KIND_OK,
    KIND_RISK_CONTROL,
    UserProfile,
    UserProfileError,
    construct_live_url,
    resolve_user_profile,
)
from dlrecorder.infrastructure.db import Database
from dlrecorder.infrastructure.http_client import HttpResponse

SEC_UID = (
    "MS4wLjABAAAAmIXKxx6CMU_PXgLlFj7GZ-t9dxvGrfHQHNKq_oF63Wjnp1q5wbSOwb4TaHi2bWum"
)
OTHER_SEC_UID = "MS4wLjABAAAAotherUserSecUidForMismatchCheck000000000000000000000000"
PROFILE_URL = f"https://www.douyin.com/user/{SEC_UID}"
SHARE_URL = f"https://www.iesdouyin.com/share/user/{SEC_UID}"
IES_API_NEEDLE = "web/api/v2/user/info"


class FakeHttpClient:
    """按 URL 子串返回预设响应（可为响应或按请求头生成响应的函数）。"""

    def __init__(self, responses) -> None:
        self._responses = list(responses)
        self.requests: list[tuple[str, dict[str, str], float]] = []

    def get(self, url, headers=None, timeout=10.0) -> HttpResponse:
        current = dict(headers or {})
        self.requests.append((url, current, timeout))
        for needle, response in self._responses:
            if needle in url:
                return response(current) if callable(response) else response
        return HttpResponse(404, b"")


def _ies_body(
    nickname: str = "理奈猫猫卷",
    unique_id: str = "rina_O3o",
    short_id: str = "0",
    sec_uid: str = SEC_UID,
) -> bytes:
    return (
        '{"status_code":0,"user_info":{"sec_uid":"%s","nickname":"%s",'
        '"unique_id":"%s","short_id":"%s","signature":"签名"}}'
        % (sec_uid, nickname, unique_id, short_id)
    ).encode("utf-8")


def _upstream_body(unique_id: str = "creator") -> bytes:
    return (
        f'{{"unique_id":"{unique_id}","verification_type":1}}'.encode("utf-8")
    )


# ---------------------------------------------------------------------------
# 链接识别
# ---------------------------------------------------------------------------
def test_extract_sec_uid_from_user_profile_urls():
    assert extract_user_sec_uid(PROFILE_URL) == SEC_UID
    assert extract_user_sec_uid(SHARE_URL) == SEC_UID
    assert extract_user_sec_uid(f"看看主页 {PROFILE_URL} 复制此链接") == SEC_UID
    assert extract_user_sec_uid(SEC_UID) == SEC_UID


def test_is_search_variants_are_equivalent():
    link_one = f"{PROFILE_URL}?is_search=1"
    link_two = f"{PROFILE_URL}?is_search=0"
    assert extract_user_sec_uid(link_one) == SEC_UID
    assert extract_user_sec_uid(link_two) == SEC_UID

    body = _ies_body()
    first = resolve_user_profile(
        link_one,
        http_client=FakeHttpClient([(IES_API_NEEDLE, HttpResponse(200, body))]),
        probe_live=False,
    )
    second = resolve_user_profile(
        link_two,
        http_client=FakeHttpClient([(IES_API_NEEDLE, HttpResponse(200, body))]),
        probe_live=False,
    )
    assert (first.sec_uid, first.nickname, first.web_rid) == (
        second.sec_uid,
        second.nickname,
        second.web_rid,
    )


def test_user_profile_input_is_detected_but_live_url_is_not():
    assert is_user_profile_input(PROFILE_URL)
    assert is_user_profile_input(SHARE_URL)
    assert not is_user_profile_input("https://live.douyin.com/95694179922")


def test_sec_uid_is_never_accepted_as_room_id():
    with pytest.raises(ValueError, match="sec_uid 不是直播间 ID"):
        validate_web_rid(PROFILE_URL)
    with pytest.raises(ValueError, match="sec_uid 不是直播间 ID"):
        validate_web_rid(f"{SHARE_URL}?is_search=1")


def test_construct_live_url_uses_unique_id_only():
    url = construct_live_url("creator")
    assert url == "https://live.douyin.com/creator"
    assert SEC_UID not in url


# ---------------------------------------------------------------------------
# 匿名优先解析
# ---------------------------------------------------------------------------
def test_anonymous_resolution_uses_public_api_without_user_cookie():
    client = FakeHttpClient([(IES_API_NEEDLE, HttpResponse(200, _ies_body()))])
    profile = resolve_user_profile(PROFILE_URL, http_client=client, probe_live=False)

    assert profile.sec_uid == SEC_UID
    assert profile.nickname == "理奈猫猫卷"
    assert profile.unique_id == "rina_O3o"
    assert profile.short_id == ""
    assert profile.web_rid == "rina_O3o"
    assert profile.source == "ies_user_info"
    assert profile.cookie_used is False
    assert profile.kind == KIND_OK
    assert client.requests[0][0].startswith(
        "https://www.iesdouyin.com/web/api/v2/user/info/"
    )
    cookie = client.requests[0][1]["Cookie"]
    assert cookie.startswith("ttwid=")
    assert "sessionid" not in cookie


def test_configured_cookie_is_only_used_when_anonymous_is_incomplete():
    def only_with_user_cookie(headers):
        if "sessionid=" in headers.get("Cookie", ""):
            return HttpResponse(200, _ies_body())
        return HttpResponse(200, b"")

    client = FakeHttpClient([(IES_API_NEEDLE, only_with_user_cookie)])
    profile = resolve_user_profile(
        PROFILE_URL,
        http_client=client,
        cookie="sessionid=user-token",
        probe_live=False,
    )

    assert profile.web_rid == "rina_O3o"
    assert profile.nickname == "理奈猫猫卷"
    assert profile.cookie_used is True
    cookies = [request[1].get("Cookie", "") for request in client.requests]
    assert any("sessionid=user-token" in value for value in cookies)
    assert cookies[0].startswith("ttwid=")


def test_ies_api_returns_other_user_is_rejected():
    client = FakeHttpClient(
        [(IES_API_NEEDLE, HttpResponse(200, _ies_body(sec_uid=OTHER_SEC_UID)))]
    )
    profile = resolve_user_profile(PROFILE_URL, http_client=client, probe_live=False)

    assert profile.sec_uid == SEC_UID
    assert profile.nickname == ""
    assert profile.web_rid == ""
    assert profile.kind == KIND_API_ERROR
    assert any("其他用户" in error for error in profile.errors)


def test_challenge_pages_are_classified_as_risk_control_not_invalid():
    challenge = b'<html><script>_$jsvmprt && __ac_nonce</script></html>'
    client = FakeHttpClient(
        [
            (IES_API_NEEDLE, HttpResponse(200, challenge)),
            ("iesdouyin.com/share/user/", HttpResponse(200, challenge)),
            ("www.douyin.com/user/", HttpResponse(200, challenge)),
            ("aweme/v1/web/user/profile/other", HttpResponse(200, b"")),
        ]
    )
    profile = resolve_user_profile(PROFILE_URL, http_client=client, probe_live=False)

    assert profile.sec_uid == SEC_UID
    assert profile.web_rid == ""
    assert profile.kind == KIND_RISK_CONTROL
    assert "nickname" in profile.missing_fields
    assert "web_rid" in profile.missing_fields


def test_missing_nickname_keeps_sec_uid_and_uses_marked_fallback_name():
    body = _ies_body(nickname="", unique_id="creator", short_id="123456")
    client = FakeHttpClient([(IES_API_NEEDLE, HttpResponse(200, body))])
    profile = resolve_user_profile(PROFILE_URL, http_client=client, probe_live=False)

    assert profile.sec_uid == SEC_UID
    assert profile.nickname == ""
    assert profile.web_rid == "creator"
    assert profile.display_name.startswith("未识别昵称_")
    assert SEC_UID[-6:] in profile.display_name
    assert "nickname" in profile.missing_fields


def test_short_id_used_when_unique_id_missing():
    body = _ies_body(nickname="主播", unique_id="", short_id="123456")
    client = FakeHttpClient([(IES_API_NEEDLE, HttpResponse(200, body))])
    profile = resolve_user_profile(PROFILE_URL, http_client=client, probe_live=False)

    assert profile.unique_id == ""
    assert profile.short_id == "123456"
    assert profile.web_rid == "123456"


def test_offline_live_status_is_not_treated_as_invalid_profile():
    body = _ies_body()
    client = FakeHttpClient([(IES_API_NEEDLE, HttpResponse(200, body))])
    profile = resolve_user_profile(PROFILE_URL, http_client=client, probe_live=False)

    assert profile.web_rid == "rina_O3o"
    assert profile.kind == KIND_OK
    assert profile.live_status is None
    assert profile.live_state_text() == "直播状态未知"

    offline = UserProfile(sec_uid=SEC_UID, nickname="主播", web_rid="creator", live_status=4)
    assert offline.live_state_text() == "未开播"
    assert offline.kind == KIND_OK


def test_invalid_profile_value_raises_clear_error():
    with pytest.raises(UserProfileError):
        resolve_user_profile(
            "https://live.douyin.com/123456789",
            http_client=FakeHttpClient([]),
            probe_live=False,
        )


# ---------------------------------------------------------------------------
# 解析器与适配层
# ---------------------------------------------------------------------------
def test_engine_parser_resolves_profile_with_configured_cookie():
    client = FakeHttpClient([(IES_API_NEEDLE, HttpResponse(200, _ies_body()))])
    parser = EngineDouyinParser(
        http_client=client,
        cookie_provider=lambda: "sessionid=engine-token",
        profile_probe_live=False,
    )
    assert parser.resolve_user_profile(PROFILE_URL) == "rina_O3o"
    # 匿名优先：首轮仍是匿名 ttwid，Cookie 只在资料不完整时使用。
    assert client.requests[0][1]["Cookie"].startswith("ttwid=")


def test_engine_parser_uses_runtime_cookie_when_anonymous_fails():
    def only_with_runtime_cookie(headers):
        if "runtime-token" in headers.get("Cookie", ""):
            return HttpResponse(200, _ies_body())
        return HttpResponse(200, b"")

    client = FakeHttpClient([(IES_API_NEEDLE, only_with_runtime_cookie)])
    parser = EngineDouyinParser(http_client=client, profile_probe_live=False)
    parser.set_cookie("sessionid=runtime-token")
    assert parser.resolve_user_profile(PROFILE_URL) == "rina_O3o"


def test_engine_parser_anonymous_when_credential_unavailable():
    class BrokenStore:
        def __call__(self):
            from dlrecorder.infrastructure.credential_store import CredentialError

            raise CredentialError("decrypt_failed", "已保存但无法解密")

    client = FakeHttpClient([(IES_API_NEEDLE, HttpResponse(200, _ies_body()))])
    parser = EngineDouyinParser(
        http_client=client,
        cookie_provider=BrokenStore(),
        profile_probe_live=False,
    )
    assert parser.resolve_user_profile(PROFILE_URL) == "rina_O3o"
    assert client.requests[0][1]["Cookie"].startswith("ttwid=")


def test_adapter_delegates_resolve_user_profile_to_source():
    class _Resolver(DouyinParser):
        def resolve_user_profile(self, value: str) -> str:
            assert value == PROFILE_URL
            return "from-source"

    adapter = DouyinParseAdapter(_Resolver(), enforce_stream_url=False)
    assert adapter.resolve_user_profile(PROFILE_URL) == "from-source"
    detail = adapter.resolve_user_profile_detail(PROFILE_URL)
    assert detail.web_rid == "from-source"
    assert detail.sec_uid == SEC_UID


# ---------------------------------------------------------------------------
# 监控服务集成
# ---------------------------------------------------------------------------
class _DetailParser(DouyinParser):
    def resolve_user_profile_detail(self, value: str):
        assert SEC_UID in value
        return UserProfile(
            sec_uid=SEC_UID,
            nickname="理奈猫猫卷",
            unique_id="unique_123",
            web_rid="unique_123",
            source="test",
        )


def test_monitor_service_stores_unique_id_and_nickname_separately(tmp_path, qt_app):
    db = Database(tmp_path / "data" / "app.db")
    service = MonitorService(db, _DetailParser(), monitor_interval_s=3600)
    try:
        profile, error = service.resolve_input(f"{PROFILE_URL}?is_search=1")
        assert error == ""
        assert profile is not None
        assert profile.web_rid == "unique_123"

        room_id = service.add_room(
            profile.web_rid,
            "",
            sec_uid=profile.sec_uid,
            nickname=profile.nickname,
        )
        assert room_id is not None
        room = service.get_room(room_id)
        assert room is not None
        assert room.web_rid == "unique_123"
        assert room.web_rid != SEC_UID
        assert room.anchor_id == SEC_UID
        assert room.nickname == "理奈猫猫卷"
        assert room.display_name == "理奈猫猫卷"

        # 重启后从数据库加载，sec_uid 与昵称分别保留。
        reloaded = db.get_room(room_id)
        assert reloaded is not None
        assert reloaded.anchor_id == SEC_UID
        assert reloaded.nickname == "理奈猫猫卷"
    finally:
        service.shutdown()


def test_monitor_service_keeps_room_when_offline(tmp_path, qt_app):
    class _OfflineParser(DouyinParser):
        def resolve_user_profile_detail(self, value: str):
            return UserProfile(
                sec_uid=SEC_UID,
                nickname="",
                unique_id="unique_offline",
                web_rid="unique_offline",
                live_status=4,
                missing_fields=("nickname",),
                source="test",
            )

    db = Database(tmp_path / "app.db")
    service = MonitorService(db, _OfflineParser(), monitor_interval_s=3600)
    try:
        profile, error = service.resolve_input(PROFILE_URL)
        assert error == ""
        assert profile is not None and profile.web_rid == "unique_offline"
        room_id = service.add_room(
            profile.web_rid, "", sec_uid=profile.sec_uid, nickname=profile.nickname
        )
        assert room_id is not None
        room = service.get_room(room_id)
        assert room is not None
        # 昵称缺失时使用明确标记的备用名称，但房间仍然建立。
        assert room.display_name.startswith("未识别昵称_")
        assert room.nickname == ""
        assert room.anchor_id == SEC_UID
    finally:
        service.shutdown()


def test_monitor_service_rejects_profile_without_monitorable_id(tmp_path, qt_app):
    class _RiskParser(DouyinParser):
        def resolve_user_profile_detail(self, value: str):
            return UserProfile(
                sec_uid=SEC_UID,
                nickname="理奈猫猫卷",
                kind=KIND_RISK_CONTROL,
                missing_fields=("web_rid",),
            )

    db = Database(tmp_path / "app.db")
    service = MonitorService(db, _RiskParser(), monitor_interval_s=3600)
    try:
        rid, error = service.resolve_web_rid(PROFILE_URL)
        assert rid is None
        assert "sec_uid=" + SEC_UID in error
        assert "理奈猫猫卷" in error
        assert "未开播不代表主页无效" in error
        assert "触发平台风控验证" in error
    finally:
        service.shutdown()


def test_monitor_service_updates_nickname_without_overwriting_custom_name(tmp_path, qt_app):
    db = Database(tmp_path / "app.db")
    service = MonitorService(db, _DetailParser(), monitor_interval_s=3600)
    try:
        room_id = service.add_room("unique_123", "", sec_uid=SEC_UID, nickname="旧昵称")
        assert room_id is not None
        service._on_room_meta_updated(room_id, "新昵称")
        room = service.get_room(room_id)
        assert room is not None
        assert room.nickname == "新昵称"
        assert room.display_name == "新昵称"

        custom_id = service.add_room(
            "unique_456", "我的备注", sec_uid=SEC_UID, nickname="旧昵称2"
        )
        assert custom_id is not None
        service._on_room_meta_updated(custom_id, "新昵称2")
        custom = service.get_room(custom_id)
        assert custom is not None
        assert custom.nickname == "新昵称2"
        assert custom.display_name == "我的备注"

        # 昵称缺失时使用的备用名称在昵称可取到后应被替换。
        fallback_id = service.add_room("unique_789", "", sec_uid=SEC_UID, nickname="")
        assert fallback_id is not None
        fallback_room = service.get_room(fallback_id)
        assert fallback_room is not None
        assert fallback_room.display_name.startswith("未识别昵称_")
        service._on_room_meta_updated(fallback_id, "补全昵称")
        fallback_room = service.get_room(fallback_id)
        assert fallback_room is not None
        assert fallback_room.nickname == "补全昵称"
        assert fallback_room.display_name == "补全昵称"
    finally:
        service.shutdown()


def test_monitor_service_supports_legacy_resolver(tmp_path, qt_app):
    class _Legacy(DouyinParser):
        def resolve_user_profile(self, value: str) -> str:
            return "legacy_id"

    db = Database(tmp_path / "app.db")
    service = MonitorService(db, _Legacy(), monitor_interval_s=3600)
    try:
        rid, error = service.resolve_web_rid(PROFILE_URL)
        assert (rid, error) == ("legacy_id", "")
    finally:
        service.shutdown()
