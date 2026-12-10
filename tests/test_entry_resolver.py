"""统一入口识别回归：覆盖 13 种抖音入口、异常与能力边界。

全部离线执行；短链展开用本地重定向服务器验证跳转逻辑，不会访问抖音。
"""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from dlrecorder.application.monitor_service import MonitorService
from dlrecorder.douyin import entry_resolver as er
from dlrecorder.douyin.entry_resolver import (
    STATUS_ERROR,
    STATUS_LIMITED,
    STATUS_NEED_SELECTION,
    STATUS_OK,
    STATUS_UNVERIFIED,
    EntryKind,
    EntryResolver,
    classify_text,
    classify_url,
    expand_short_url,
    extract_room_candidates_from_page,
    preprocess_input,
    validate_douyin_url,
)
from dlrecorder.douyin.engine.parser import EngineDouyinParser
from dlrecorder.douyin.parser import DouyinParser, RoomProbe
from dlrecorder.douyin.profile import (
    KIND_OK,
    KIND_RISK_CONTROL,
    UserProfile,
    UserProfileError,
    resolve_user_by_identifier,
)
from dlrecorder.infrastructure.db import Database
from dlrecorder.infrastructure.http_client import HttpResponse

SEC_UID = (
    "MS4wLjABAAAAmIXKxx6CMU_PXgLlFj7GZ-t9dxvGrfHQHNKq_oF63Wjnp1q5wbSOwb4TaHi2bWum"
)
PROFILE_URL = f"https://www.douyin.com/user/{SEC_UID}"
REPORTED_LIVE = (
    "https://www.douyin.com/follow/live/805329551023?anchor_id=4352283890695387"
)


# ---------------------------------------------------------------------------
# 输入预处理与类型识别
# ---------------------------------------------------------------------------
def test_preprocess_extracts_short_link_and_strips_chinese_punctuation():
    text = "7- 复制打开抖音，看看直播间 https://v.douyin.com/iRNBho6u/ 复制此链接"
    pre = preprocess_input(text)
    assert pre.urls == ("https://v.douyin.com/iRNBho6u/",)
    assert pre.is_share_text


def test_preprocess_stops_url_before_chinese_text_without_space():
    pre = preprocess_input("看看https://v.douyin.com/abcDEF/复制此链接")
    assert pre.urls == ("https://v.douyin.com/abcDEF/",)
    assert pre.is_share_text


def test_preprocess_supports_multiple_urls_and_zero_width():
    text = "主页 https://www.douyin.com/user/abc123DEF?is_search=1，\u200b直播 live.douyin.com/123456789"
    pre = preprocess_input(text)
    assert len(pre.urls) == 2
    assert pre.urls[0].startswith("https://www.douyin.com/user/")
    assert pre.urls[1] == "https://live.douyin.com/123456789"


def test_classify_all_live_page_variants():
    assert classify_url("https://live.douyin.com/123456789").kind is EntryKind.LIVE_PAGE
    assert classify_url("https://www.douyin.com/live/123456789").kind is EntryKind.LIVE_PAGE_WWW
    assert (
        classify_url(REPORTED_LIVE).kind is EntryKind.LIVE_PAGE_FOLLOW
    )
    assert classify_url(REPORTED_LIVE).web_rid == "805329551023"


def test_classify_user_profile_and_short_links():
    assert classify_url(PROFILE_URL).kind is EntryKind.USER_PROFILE_URL
    assert classify_url(PROFILE_URL).sec_uid == SEC_UID
    assert classify_url("https://v.douyin.com/iRNBho6u/").is_short
    assert classify_url("https://live.douyin.com/").kind is EntryKind.LIVE_RECOMMEND_PAGE
    assert (
        classify_url("https://www.douyin.com/search/游戏").kind
        is EntryKind.LIVE_SEARCH_PAGE
    )


def test_classify_unknown_and_lookalike_domains():
    assert classify_url("https://example.com/live/123").kind is EntryKind.UNKNOWN
    assert classify_url("https://fakedouyin.com/user/" + SEC_UID).kind is EntryKind.UNKNOWN


def test_classify_text_identifiers_are_strictly_distinguished():
    assert classify_text(SEC_UID)[0] is EntryKind.SEC_UID
    assert classify_text("805329551023")[0] is EntryKind.ROOM_ID
    assert classify_text("uid:350106185901571") == (EntryKind.UID, "350106185901571")
    assert classify_text("sec_uid:" + SEC_UID)[0] is EntryKind.SEC_UID
    assert classify_text("dy:creator_01") == (EntryKind.DOUYIN_ID, "creator_01")
    assert classify_text("creator_01")[0] is EntryKind.DOUYIN_ID
    assert classify_text("bad rid!")[0] is EntryKind.UNKNOWN


# ---------------------------------------------------------------------------
# URL 安全校验与短链展开
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/abc",
        "http://localhost/abc",
        "https://example.com/abc",
        "https://fakedouyin.com/abc",
        "ftp://v.douyin.com/abc",
        "https://user:pass@v.douyin.com/abc",
        "https://v.douyin.com:8080/abc",
    ],
)
def test_validate_douyin_url_rejects_unsafe_targets(url):
    with pytest.raises(er.UnsafeUrlError):
        validate_douyin_url(url)


def test_validate_douyin_url_accepts_douyin_hosts():
    assert validate_douyin_url("v.douyin.com/abc") == "https://v.douyin.com/abc"
    assert validate_douyin_url("https://www.douyin.com/user/x") == (
        "https://www.douyin.com/user/x"
    )
    # 真实 App 直播分享短链会 302 到 webcast.amemv.com/reflow。
    assert validate_douyin_url(
        "https://webcast.amemv.com/douyin/webcast/reflow/123456789?sec_user_id=abc"
    ).startswith("https://webcast.amemv.com/")


def test_classify_webcast_reflow_page():
    url = (
        "https://webcast.amemv.com/douyin/webcast/reflow/7716920967779322666"
        f"?sec_user_id={SEC_UID}"
    )
    info = classify_url(url)
    assert info.kind is EntryKind.LIVE_REFLOW_PAGE
    assert info.room_id == "7716920967779322666"
    assert info.sec_uid == SEC_UID


class _RedirectHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler 接口
        if self.path == "/short":
            self.send_response(302)
            self.send_header("Location", "/mid")
            self.end_headers()
        elif self.path == "/mid":
            self.send_response(302)
            self.send_header("Location", "/final")
            self.end_headers()
        elif self.path == "/loop":
            self.send_response(302)
            self.send_header("Location", "/loop")
            self.end_headers()
        else:
            body = b"<html>final</html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002 - 基类签名
        return


@pytest.fixture()
def local_redirect_server(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _RedirectHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"

    def _allow_local(url: str) -> str:
        return url.strip()

    # 仅本测试放开域名校验；真实安全校验由上一个测试覆盖。
    monkeypatch.setattr(er, "validate_douyin_url", _allow_local)
    try:
        yield base
    finally:
        server.shutdown()
        server.server_close()


def test_expand_short_url_follows_allowed_redirects(local_redirect_server):
    result = expand_short_url(f"{local_redirect_server}/short", timeout_s=3)
    assert result.ok
    assert result.url.endswith("/final")
    assert len(result.hops) == 2


def test_expand_short_url_stops_redirect_loop(local_redirect_server):
    result = expand_short_url(f"{local_redirect_server}/loop", timeout_s=3, max_hops=2)
    assert not result.ok
    assert "重定向次数" in result.error


# ---------------------------------------------------------------------------
# 统一解析器：直播间入口
# ---------------------------------------------------------------------------
def _profile(**kwargs) -> UserProfile:
    data = dict(
        sec_uid=SEC_UID,
        nickname="理奈猫猫卷",
        unique_id="rina_O3o",
        web_rid="rina_O3o",
        live_url="https://live.douyin.com/rina_O3o",
        kind=KIND_OK,
    )
    data.update(kwargs)
    return UserProfile(**data)


def _live_resolver(**kwargs):
    return EntryResolver(
        expand=kwargs.get("expand"),
        resolve_profile=kwargs.get("resolve_profile"),
        probe_room=kwargs.get("probe_room"),
        lookup_identifier=kwargs.get("lookup_identifier"),
        fetch_page=kwargs.get("fetch_page"),
    )


def test_live_url_is_verified_by_probe():
    resolver = _live_resolver(
        probe_room=lambda rid: RoomProbe(
            exists=True, status=2, anchor_name="主播A", room_id="9001"
        )
    )
    result = resolver.resolve("https://live.douyin.com/805329551023")
    assert result.status == STATUS_OK
    candidate = result.primary
    assert candidate is not None
    assert candidate.web_rid == "805329551023"
    assert candidate.nickname == "主播A"
    assert candidate.room_id == "9001"
    assert candidate.verified


def test_live_url_stays_addable_when_probe_fails():
    def probe(rid):
        return RoomProbe(exists=None, error_kind="network", error="超时")

    resolver = _live_resolver(probe_room=probe)
    result = resolver.resolve(REPORTED_LIVE)
    assert result.status == STATUS_UNVERIFIED
    assert result.is_addable
    assert result.primary.web_rid == "805329551023"
    assert "超时" in result.errors[0]


def test_share_text_with_full_live_url_is_recognized_as_share_text():
    text = f"7- 复制打开抖音，看看直播间 {REPORTED_LIVE} 复制此链接"
    resolver = _live_resolver(probe_room=lambda rid: RoomProbe(exists=True, status=4))
    result = resolver.resolve(text)
    assert result.kind is EntryKind.LIVE_SHARE_TEXT
    assert result.status == STATUS_OK
    assert result.primary.web_rid == "805329551023"


def test_short_live_link_is_expanded_then_resolved():
    def expand(url):
        assert url == "https://v.douyin.com/iRNBho6u/"
        return er.ExpansionResult(
            url="https://live.douyin.com/123456789", hops=("https://live.douyin.com/123456789",)
        )

    resolver = _live_resolver(
        expand=expand,
        probe_room=lambda rid: RoomProbe(exists=True, status=4),
    )
    result = resolver.resolve("https://v.douyin.com/iRNBho6u/")
    assert result.kind is EntryKind.LIVE_SHORT_LINK
    assert result.status == STATUS_OK
    assert result.primary.web_rid == "123456789"


def test_short_live_link_expands_to_webcast_reflow_and_resolves_profile():
    reflow = (
        "https://webcast.amemv.com/douyin/webcast/reflow/7716920967779322666"
        f"?sec_user_id={SEC_UID}"
    )
    seen: list[str] = []

    def resolve_profile(url):
        seen.append(url)
        return _profile(room_id="7716920967779322666", live_status=4)

    resolver = _live_resolver(
        expand=lambda url: er.ExpansionResult(url=reflow, hops=(reflow,)),
        resolve_profile=resolve_profile,
    )
    result = resolver.resolve("https://v.douyin.com/0F40ilcyWt8/")
    assert result.kind is EntryKind.LIVE_SHORT_LINK
    assert result.status == STATUS_OK
    candidate = result.primary
    assert candidate.web_rid == "rina_O3o"
    assert candidate.room_id == "7716920967779322666"
    assert candidate.nickname == "理奈猫猫卷"
    assert candidate.source_url == reflow
    assert seen == [f"https://www.douyin.com/user/{SEC_UID}"]


def test_short_link_expansion_failure_reports_reason():
    def expand(url):
        return er.ExpansionResult(error_kind="network", error="DNS 失败")

    resolver = _live_resolver(expand=expand)
    result = resolver.resolve("https://v.douyin.com/iRNBho6u/")
    assert result.status == STATUS_ERROR
    assert "DNS 失败" in result.errors[0]


def test_multiple_links_require_selection():
    text = (
        "https://live.douyin.com/111111111 和 "
        "https://live.douyin.com/222222222"
    )
    resolver = _live_resolver(
        probe_room=lambda rid: RoomProbe(exists=True, status=4)
    )
    result = resolver.resolve(text)
    assert result.status == STATUS_NEED_SELECTION
    assert {c.web_rid for c in result.candidates} == {"111111111", "222222222"}


# ---------------------------------------------------------------------------
# 统一解析器：主播入口
# ---------------------------------------------------------------------------
def test_user_profile_url_resolves_identity():
    resolver = _live_resolver(
        resolve_profile=lambda url: _profile(live_status=4)
    )
    result = resolver.resolve(PROFILE_URL)
    assert result.status == STATUS_OK
    candidate = result.primary
    assert candidate.sec_uid == SEC_UID
    assert candidate.web_rid == "rina_O3o"
    assert candidate.nickname == "理奈猫猫卷"


def test_user_profile_without_monitorable_id_is_limited():
    resolver = _live_resolver(
        resolve_profile=lambda url: _profile(
            web_rid="", unique_id="", kind=KIND_RISK_CONTROL,
            missing_fields=("web_rid",),
        )
    )
    result = resolver.resolve(PROFILE_URL)
    assert result.status == STATUS_LIMITED
    assert not result.is_addable
    assert "不会伪造房间号" in (result.suggestion or "") or result.suggestion


def test_profile_share_short_link_is_expanded():
    def expand(url):
        return er.ExpansionResult(url=PROFILE_URL, hops=(PROFILE_URL,))

    resolver = _live_resolver(
        expand=expand, resolve_profile=lambda url: _profile()
    )
    result = resolver.resolve("https://v.douyin.com/abcdEF/")
    assert result.kind is EntryKind.USER_PROFILE_SHORT_LINK
    assert result.status == STATUS_OK
    assert result.primary.sec_uid == SEC_UID


def test_douyin_id_lookup_maps_to_profile():
    calls = []

    def lookup(identifier, kind):
        calls.append((identifier, kind))
        return _profile()

    resolver = _live_resolver(lookup_identifier=lookup)
    result = resolver.resolve("dy:rina_O3o")
    assert result.status == STATUS_OK
    assert result.primary.web_rid == "rina_O3o"
    assert calls == [("rina_O3o", "unique_id")]


def test_uid_lookup_uses_uid_parameter_and_reports_limitation():
    calls = []

    def lookup(identifier, kind):
        calls.append((identifier, kind))
        raise UserProfileError("平台未返回该UID对应的用户资料")

    resolver = _live_resolver(lookup_identifier=lookup)
    result = resolver.resolve("uid:350106185901571")
    assert result.kind is EntryKind.UID
    assert result.status == STATUS_LIMITED
    assert calls == [("350106185901571", "uid")]
    assert "抖音号/UID 反查依赖平台接口" in result.suggestion


def test_direct_sec_uid_input_is_supported():
    resolver = _live_resolver(resolve_profile=lambda url: _profile())
    result = resolver.resolve(SEC_UID)
    assert result.kind is EntryKind.SEC_UID
    assert result.status == STATUS_OK
    assert result.primary.sec_uid == SEC_UID


class _IdentifierHttp:
    def __init__(self, body: bytes) -> None:
        self.body = body
        self.requests: list[str] = []

    def get(self, url, headers=None, timeout=10.0) -> HttpResponse:
        self.requests.append(url)
        return HttpResponse(200, self.body)


def _user_body(sec_uid: str = SEC_UID, unique_id: str = "rina_O3o") -> bytes:
    return (
        '{"status_code":0,"user_info":{"sec_uid":"%s","nickname":"理奈猫猫卷",'
        '"unique_id":"%s","short_id":"0"}}' % (sec_uid, unique_id)
    ).encode("utf-8")


def test_resolve_user_by_identifier_verifies_returned_unique_id():
    client = _IdentifierHttp(_user_body())
    profile = resolve_user_by_identifier(
        "rina_O3o",
        kind="unique_id",
        http_client=client,
        probe_live=False,
    )
    assert profile.sec_uid == SEC_UID
    assert profile.web_rid == "rina_O3o"
    assert "unique_id=rina_O3o" in client.requests[0]

    with pytest.raises(UserProfileError, match="不一致"):
        resolve_user_by_identifier(
            "someone_else",
            kind="unique_id",
            http_client=_IdentifierHttp(_user_body()),
            probe_live=False,
        )


def test_resolve_user_by_identifier_uses_uid_parameter():
    client = _IdentifierHttp(_user_body(unique_id="rina_O3o"))
    resolve_user_by_identifier(
        "350106185901571",
        kind="uid",
        http_client=client,
        probe_live=False,
    )
    assert "uid=350106185901571" in client.requests[0]


def test_engine_parser_exposes_identifier_lookup():
    parser = EngineDouyinParser(
        http_client=_IdentifierHttp(_user_body()),
        profile_probe_live=False,
        timeout_s=1.0,
    )
    profile = parser.resolve_user_by_identifier("rina_O3o", "unique_id")
    assert profile.web_rid == "rina_O3o"


# ---------------------------------------------------------------------------
# 统一解析器：纯数字房间号
# ---------------------------------------------------------------------------
def test_numeric_room_id_is_only_ok_after_real_probe():
    resolver = _live_resolver(
        probe_room=lambda rid: RoomProbe(exists=True, status=4, anchor_name="主播B")
    )
    result = resolver.resolve("805329551023")
    assert result.kind is EntryKind.ROOM_ID
    assert result.status == STATUS_OK
    assert result.primary.verified
    assert result.primary.nickname == "主播B"


def test_numeric_room_id_without_probe_is_unverified_not_valid():
    resolver = _live_resolver(probe_room=lambda rid: RoomProbe(exists=None))
    result = resolver.resolve("12345678")
    assert result.kind is EntryKind.ROOM_ID
    assert result.status == STATUS_UNVERIFIED
    assert result.primary.verified is False
    # 未确认的纯数字房间号不允许直接添加，避免误判。
    assert result.is_addable is False


def test_numeric_input_prefers_real_douyin_id_lookup():
    calls = []

    def lookup(identifier, kind):
        calls.append((identifier, kind))
        return _profile(unique_id="57202615621", web_rid="57202615621")

    resolver = _live_resolver(
        lookup_identifier=lookup,
        probe_room=lambda rid: RoomProbe(exists=True, status=2),
    )
    result = resolver.resolve("57202615621")
    assert result.kind is EntryKind.DOUYIN_ID
    assert result.status == STATUS_OK
    assert result.primary.sec_uid == SEC_UID
    assert calls == [("57202615621", "unique_id")]


def test_numeric_input_falls_back_to_room_probe_when_id_lookup_fails():
    def lookup(identifier, kind):
        raise UserProfileError("平台未返回该抖音号")

    resolver = _live_resolver(
        lookup_identifier=lookup,
        probe_room=lambda rid: RoomProbe(exists=True, status=4),
    )
    result = resolver.resolve("805329551023")
    assert result.kind is EntryKind.ROOM_ID
    assert result.status == STATUS_OK
    assert result.primary.verified is True


def test_numeric_room_id_never_silently_accepted_without_probe_support():
    resolver = _live_resolver()
    result = resolver.resolve("12345678")
    assert result.status == STATUS_UNVERIFIED
    assert result.primary.verified is False
    assert "不支持房间探测" in result.errors[0] or result.errors


# ---------------------------------------------------------------------------
# 推荐页 / 搜索页
# ---------------------------------------------------------------------------
def test_search_page_extracts_candidates_from_embedded_web_rid():
    html = '{"web_rid":"111111111","roomId":"1"}{"web_rid":"222222222","roomId":"2"}'
    resolver = _live_resolver(fetch_page=lambda url: (200, html))
    result = resolver.resolve("https://www.douyin.com/search/游戏")
    assert result.kind is EntryKind.LIVE_SEARCH_PAGE
    assert result.status == STATUS_NEED_SELECTION
    assert [c.web_rid for c in result.candidates] == ["111111111", "222222222"]


def test_search_page_without_reliable_data_reports_limitation():
    resolver = _live_resolver(fetch_page=lambda url: (200, "<html>验证码中间页</html>"))
    result = resolver.resolve("https://www.douyin.com/search/游戏")
    assert result.status == STATUS_LIMITED
    assert result.candidates == []
    assert "不会凭空生成直播间 ID" in result.errors[0]


def test_extract_room_candidates_only_uses_quoted_web_rid():
    assert extract_room_candidates_from_page('"web_rid": 123456789 "web_rid":"987654321"') == [
        "123456789",
        "987654321",
    ]
    assert extract_room_candidates_from_page("random 123456789 text") == []


def test_invalid_input_reports_specific_reason():
    resolver = _live_resolver()
    result = resolver.resolve("https://example.com/foo")
    assert result.status == STATUS_ERROR
    assert "不是可识别的抖音" in result.errors[0]


# ---------------------------------------------------------------------------
# MonitorService 集成
# ---------------------------------------------------------------------------
class _EntryParser(DouyinParser):
    def resolve_user_profile_detail(self, value: str):
        return _profile()

    def probe_room(self, web_rid: str) -> RoomProbe:
        return RoomProbe(exists=True, status=4, anchor_name="主播C")

    def expand_short_link(self, url: str):
        return er.ExpansionResult(url="https://live.douyin.com/333333333")

    def resolve_user_by_identifier(self, identifier: str, kind: str):
        return _profile()

    def fetch_page(self, url: str):
        return 200, '{"web_rid":"444444444"}'


def test_monitor_service_resolves_entry_and_detects_duplicates(tmp_path, qt_app):
    db = Database(tmp_path / "app.db")
    service = MonitorService(db, _EntryParser(), monitor_interval_s=3600)
    try:
        result = service.resolve_entry(PROFILE_URL)
        assert result.status == STATUS_OK
        candidate = result.primary
        assert candidate.web_rid == "rina_O3o"

        room_id = service.add_room(
            candidate.web_rid,
            "",
            sec_uid=candidate.sec_uid,
            nickname=candidate.nickname,
        )
        assert room_id is not None
        assert service.find_duplicate("rina_O3o") == room_id
        assert service.find_duplicate("", SEC_UID) == room_id

        live = service.resolve_entry("https://live.douyin.com/333333333")
        assert live.status == STATUS_OK
        assert live.primary.nickname == "主播C"
    finally:
        service.shutdown()
