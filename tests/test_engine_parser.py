"""引擎解析器适配层测试（不访问网络）。"""
from __future__ import annotations

import asyncio

import httpx
import pytest

from dlrecorder.douyin.engine.douyin import (
    EngineError,
    RiskControlError,
    RoomSnapshot,
    RoomUnavailableError,
    StreamInfoMissingError,
    quality_index,
)
from dlrecorder.douyin.engine.parser import EngineDouyinParser
from dlrecorder.domain.states import ParseResult
from dlrecorder.douyin.parser import ParseDetail
from dlrecorder.infrastructure.credential_store import CredentialError


def _live_snapshot(**kwargs) -> RoomSnapshot:
    return RoomSnapshot(
        status=2,
        anchor_name="主播",
        title="标题",
        flv_url="https://example.invalid/live.flv",
        hls_url="https://example.invalid/live.m3u8",
        quality="UHD",
        **kwargs,
    )


def test_douyin_http_clients_keep_tls_verification(monkeypatch):
    """防止后续为绕过网络错误再次全局关闭证书校验。"""
    created: list[httpx.AsyncClient] = []
    real_client = httpx.AsyncClient

    class RecordingClient(real_client):
        def __init__(self, *args, **kwargs):
            created.append(self)
            assert kwargs.get("verify") is True
            super().__init__(*args, **kwargs)

    class StubTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            return httpx.Response(200, text="{}", request=request)

    def client_with_transport(*args, **kwargs):
        kwargs["transport"] = StubTransport()
        return RecordingClient(*args, **kwargs)

    monkeypatch.setattr(
        "dlrecorder.douyin.engine.douyin.httpx.AsyncClient",
        client_with_transport,
    )
    from dlrecorder.douyin.engine import douyin as engine

    asyncio.run(engine._get_text("https://example.invalid", {}, 1.0))
    assert asyncio.run(engine._url_alive("https://example.invalid", 1.0)) is True
    assert len(created) == 2


def test_live_snapshot_maps_to_success_with_stream_url():
    parser = EngineDouyinParser(snapshot_provider=lambda rid, **kw: _live_snapshot())
    detail = parser.fetch_and_parse_detail("123")
    assert detail.result == ParseResult.SUCCESS
    assert detail.status == 2
    assert detail.stream_url == "https://example.invalid/live.flv"


def test_offline_snapshot_has_no_stream_url():
    parser = EngineDouyinParser(
        snapshot_provider=lambda rid, **kw: RoomSnapshot(4, "主播", "标题", None, None, "UHD")
    )
    detail = parser.fetch_and_parse_detail("123")
    assert detail.result == ParseResult.SUCCESS
    assert detail.status == 4
    assert detail.stream_url is None


def test_risk_control_maps_to_risk_control_result():
    def provider(rid, **kw):
        raise RiskControlError("接口返回空响应")

    detail = EngineDouyinParser(snapshot_provider=provider).fetch_and_parse_detail("123")
    assert detail.result == ParseResult.RISK_CONTROL
    assert detail.status is None


def test_stream_missing_is_not_reported_as_live():
    def provider(rid, **kw):
        raise StreamInfoMissingError("直播中但未取得可用流地址")

    detail = EngineDouyinParser(snapshot_provider=provider).fetch_and_parse_detail("123")
    assert detail.result == ParseResult.API_MALFORMED


def test_room_unavailable_maps_to_malformed():
    def provider(rid, **kw):
        raise RoomUnavailableError("接口未返回房间数据")

    detail = EngineDouyinParser(snapshot_provider=provider).fetch_and_parse_detail("123")
    assert detail.result == ParseResult.API_MALFORMED


def test_transport_error_maps_to_network_error():
    def provider(rid, **kw):
        raise EngineError("网络请求失败: timeout")

    detail = EngineDouyinParser(snapshot_provider=provider).fetch_and_parse_detail("123")
    assert detail.result == ParseResult.NETWORK_ERROR


def test_fallback_used_when_primary_risk_control():
    class FakeFallback:
        def fetch_and_parse_detail(self, web_rid: str) -> ParseDetail:
            return ParseDetail(ParseResult.SUCCESS, 2, "https://example.invalid/fallback.flv")

    def provider(rid, **kw):
        raise RiskControlError("风控")

    detail = EngineDouyinParser(
        snapshot_provider=provider, fallback=FakeFallback()
    ).fetch_and_parse_detail("123")
    assert detail.result == ParseResult.SUCCESS
    assert detail.stream_url == "https://example.invalid/fallback.flv"


def test_fallback_failure_keeps_primary_result():
    class FailingFallback:
        def fetch_and_parse_detail(self, web_rid: str) -> ParseDetail:
            return ParseDetail(ParseResult.API_MALFORMED)

    def provider(rid, **kw):
        raise RiskControlError("风控")

    detail = EngineDouyinParser(
        snapshot_provider=provider, fallback=FailingFallback()
    ).fetch_and_parse_detail("123")
    assert detail.result == ParseResult.RISK_CONTROL


def test_empty_web_rid_rejected():
    parser = EngineDouyinParser(snapshot_provider=lambda rid, **kw: _live_snapshot())
    try:
        parser.fetch_and_parse_detail("  ")
    except ValueError:
        pass
    else:  # pragma: no cover - 断言失败路径
        raise AssertionError("空 web_rid 应抛出 ValueError")


def test_quality_index_matches_upstream_mapping():
    assert quality_index("OD") == ("OD", 0)
    assert quality_index("UHD") == ("UHD", 1)
    assert quality_index("HD") == ("HD", 2)
    assert quality_index("SD") == ("SD", 3)
    assert quality_index("LD") == ("LD", 4)
    assert quality_index("") == ("OD", 0)


def test_snapshot_receives_configured_quality_and_cookie():
    seen = {}

    def provider(rid, **kwargs):
        seen.update(kwargs)
        return _live_snapshot()

    parser = EngineDouyinParser(
        quality="HD",
        snapshot_provider=provider,
        cookie_provider=lambda: "sessionid=abc; ttwid=xyz",
    )
    parser.fetch_and_parse_detail("123")
    assert seen["quality"] == "HD"
    assert seen["cookie"] == "sessionid=abc; ttwid=xyz"


def test_runtime_quality_and_cookie_updates_take_effect():
    seen = {}

    def provider(rid, **kwargs):
        seen.clear()
        seen.update(kwargs)
        return _live_snapshot()

    parser = EngineDouyinParser(snapshot_provider=provider)
    parser.set_quality("LD")
    parser.set_cookie("sessionid=one")
    parser.fetch_and_parse_detail("123")
    assert seen["quality"] == "LD"
    assert seen["cookie"] == "sessionid=one"

    parser.set_cookie(None)
    parser.fetch_and_parse_detail("123")
    assert seen["cookie"] is None


def test_cookie_provider_failure_falls_back_to_anonymous():
    def broken():
        raise CredentialError("read_failed", "已保存但读取失败")

    seen: dict = {}

    def snapshot(rid, **kwargs):
        seen.update(kwargs)
        return _live_snapshot()

    parser = EngineDouyinParser(snapshot_provider=snapshot, cookie_provider=broken)
    detail = parser.fetch_and_parse_detail("123")
    # Cookie 仅为可选增强：凭据不可用时按匿名请求继续，监控不中断。
    assert detail.result == ParseResult.SUCCESS
    assert seen["cookie"] is None
