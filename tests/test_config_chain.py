"""Cookie / 代理全链路回归（全部离线，不访问真实抖音）。"""
from __future__ import annotations

import http.cookiejar
import sys
import urllib.request
from unittest.mock import MagicMock

import pytest

from dlrecorder.application.app import _build_parser
from dlrecorder.application.monitor_service import MonitorService
from dlrecorder.application.settings_service import SettingsService
from dlrecorder.douyin.engine.douyin import RoomSnapshot
from dlrecorder.douyin.engine.parser import EngineDouyinParser
from dlrecorder.douyin.parser import DouyinParser, RealDouyinParser
from dlrecorder.domain.models import extract_user_sec_uid, is_user_profile_input
from dlrecorder.domain.states import ParseResult
from dlrecorder.infrastructure import credential_store as credential_store_module
from dlrecorder.infrastructure.config import AppConfig, resolve_base_dir
from dlrecorder.infrastructure.credential_store import (
    CredentialError,
    CredentialStatus,
    CredentialStore,
)
from dlrecorder.infrastructure.db import Database
from dlrecorder.infrastructure.http_client import HttpClient, HttpResponse
from dlrecorder.infrastructure.proxy import ProxySettings
from dlrecorder.presentation.widgets import SettingsPanel

SEC_UID = "MS4wLjABAAAAzyCdxO1Jb_W-m_NRKBkJFNa9DPE3ky-PQvCTYg6nZzDITLZsfbrjkf2fTWGJ5fxq"
PROFILE_URL = f"https://www.douyin.com/user/{SEC_UID}?from_tab_name=main&is_search=0"


class RecordingClient(HttpClient):
    def __init__(self, response: HttpResponse | None = None) -> None:
        self.response = response or HttpResponse(200, b"")
        self.calls: list[tuple[str, dict[str, str], float]] = []

    def get(self, url, headers=None, timeout=10.0) -> HttpResponse:
        self.calls.append((url, dict(headers or {}), timeout))
        return self.response


def _live_snapshot() -> RoomSnapshot:
    return RoomSnapshot(2, "主播", "标题", None, None, "UHD")


# ---------------------------------------------------------------------------
# Cookie 主链路 / 回退链路
# ---------------------------------------------------------------------------
def test_primary_chain_passes_cookie_and_proxy_to_snapshot():
    seen: dict = {}
    proxy = ProxySettings.from_env({})

    def snapshot(rid, **kwargs):
        seen.update(kwargs)
        return _live_snapshot()

    parser = EngineDouyinParser(
        snapshot_provider=snapshot,
        cookie_provider=lambda: "sessionid=main",
        http_client=RecordingClient(),
        proxy=proxy,
    )
    detail = parser.fetch_and_parse_detail("639931851799")

    assert seen["cookie"] == "sessionid=main"
    assert seen["proxy"] is proxy
    assert detail.result == ParseResult.SUCCESS


def test_invalid_cookie_falls_back_to_anonymous_on_snapshot_failure():
    from dlrecorder.douyin.engine.douyin import RiskControlError

    calls: list[dict] = []

    def snapshot(rid, **kwargs):
        calls.append(dict(kwargs))
        if kwargs.get("cookie"):
            raise RiskControlError("Cookie 已失效")
        return _live_snapshot()

    parser = EngineDouyinParser(
        snapshot_provider=snapshot,
        cookie_provider=lambda: "sessionid=expired",
        http_client=RecordingClient(),
    )
    detail = parser.fetch_and_parse_detail("639931851799")

    assert detail.result == ParseResult.SUCCESS
    assert calls[0]["cookie"] == "sessionid=expired"
    assert calls[1]["cookie"] is None


def test_fallback_chain_passes_cookie():
    client = RecordingClient(HttpResponse(200, b"<html></html>"))
    parser = RealDouyinParser(client, cookie_provider=lambda: "sessionid=fallback")
    parser.fetch_and_parse_detail("123456789")
    assert client.calls[0][1]["Cookie"] == "sessionid=fallback"


def test_fallback_chain_anonymous_when_cookie_not_configured():
    client = RecordingClient(HttpResponse(200, b"<html></html>"))
    parser = RealDouyinParser(client)
    parser.fetch_and_parse_detail("123456789")
    assert "Cookie" not in client.calls[0][1]


def test_fallback_chain_falls_back_to_anonymous_on_credential_error():
    def broken():
        raise CredentialError("decrypt_failed", "已保存但无法解密")

    client = RecordingClient(HttpResponse(200, b"<html></html>"))
    parser = RealDouyinParser(client, cookie_provider=broken)
    detail = parser.fetch_and_parse_detail("123456789")
    # Cookie 不可用不得阻断解析：本次按匿名请求继续。
    assert "Cookie" not in client.calls[0][1]
    assert detail.result == ParseResult.API_MALFORMED


def test_build_parser_shares_client_and_proxy_between_main_and_fallback(
    monkeypatch,
):
    monkeypatch.setenv("DLR_PARSER", "real")
    client = RecordingClient()
    proxy = ProxySettings.from_env({})
    provider = lambda: "sessionid=shared"  # noqa: E731
    adapter = _build_parser(
        cookie_provider=provider, proxy=proxy, http_client=client
    )
    engine = adapter.source
    fallback = engine._fallback

    assert engine._profile_http is client
    assert fallback.http_client is client
    assert engine._proxy is proxy
    assert fallback._cookie_provider is provider


# ---------------------------------------------------------------------------
# 凭据状态
# ---------------------------------------------------------------------------
def test_cookie_not_configured_state(tmp_path):
    store = CredentialStore(tmp_path)
    state = store.status()
    assert state.state == "not_configured"
    assert state.configured is False
    assert state.usable is False
    assert store.load_cookie() is None
    assert "未配置" in store.describe()


def test_cookie_decrypt_failure_is_not_silently_anonymous(tmp_path, monkeypatch):
    store = CredentialStore(tmp_path)
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_bytes(b"DLR1not-a-valid-dpapi-blob")

    def fail(_data: bytes) -> bytes:
        raise OSError("DPAPI 解密失败")

    monkeypatch.setattr(credential_store_module, "_unprotect", fail)
    with pytest.raises(CredentialError) as excinfo:
        store.load_cookie()
    assert excinfo.value.kind == "decrypt_failed"

    state = store.status()
    assert state.state == "decrypt_failed"
    assert state.configured is True
    assert state.usable is False
    assert "无法解密" in state.message


def test_cookie_read_failure_state(tmp_path):
    store = CredentialStore(tmp_path)
    fake_path = MagicMock()
    fake_path.is_file.return_value = True
    fake_path.stat.return_value.st_size = 128
    fake_path.read_bytes.side_effect = OSError("permission denied")
    store._path = fake_path

    state = store.status()
    assert state.state == "read_failed"
    assert state.usable is False
    assert "读取失败" in state.message
    with pytest.raises(CredentialError) as excinfo:
        store.load_cookie()
    assert excinfo.value.kind == "read_failed"


@pytest.mark.skipif(sys.platform != "win32", reason="仅 Windows DPAPI")
def test_cookie_loaded_state_is_usable(tmp_path):
    store = CredentialStore(tmp_path)
    store.save_cookie("sessionid=valid")
    state = store.status()
    assert state.state == "loaded"
    assert state.configured is True
    assert state.usable is True
    assert state.length > 0
    assert store.load_cookie() == "sessionid=valid"


# ---------------------------------------------------------------------------
# 设置界面状态与数据目录/代理展示
# ---------------------------------------------------------------------------
def test_settings_panel_cookie_status_matches_actual_state(tmp_path, qt_app):
    db = Database(tmp_path / "app.db")
    config = AppConfig.from_base_dir(tmp_path, source="测试目录")
    service = SettingsService(db, config)
    panel = SettingsPanel(service, service.load())

    assert panel.cookie_status.text() == service.cookie_status()
    assert str(tmp_path / "data") in panel.data_dir_label.text()
    assert "测试目录" in panel.data_dir_label.text()
    assert panel.proxy_status_label.text() == service.proxy_status()


def test_settings_panel_shows_decrypt_failure_state(tmp_path, qt_app):
    class BrokenStore:
        def status(self):
            return CredentialStatus(
                "decrypt_failed", "已保存但无法解密（请重新导入或清除）", True, False
            )

        def load_cookie(self):
            raise CredentialError("decrypt_failed", "已保存但无法解密")

        def has_cookie(self):
            return True

        def save_cookie(self, cookie):
            raise AssertionError("不应保存")

        def clear_cookie(self):
            return None

    db = Database(tmp_path / "app.db")
    config = AppConfig.from_base_dir(tmp_path, source="测试目录")
    service = SettingsService(db, config, credential_store=BrokenStore())
    panel = SettingsPanel(service, service.load())

    assert panel.cookie_status.text() == "已保存但无法解密（请重新导入或清除）"


# ---------------------------------------------------------------------------
# 代理
# ---------------------------------------------------------------------------
def test_proxy_settings_redacts_credentials_and_builds_opener():
    proxy = ProxySettings.from_env(
        {
            "HTTP_PROXY": "http://alice:s3cret@127.0.0.1:8080",
            "NO_PROXY": "localhost",
        }
    )
    text = proxy.describe()
    assert proxy.enabled is True
    assert "127.0.0.1:8080" in text
    assert "s3cret" not in text
    assert "alice" not in text

    jar = http.cookiejar.CookieJar()
    opener = proxy.build_opener(jar)
    proxy_handlers = [
        h for h in opener.handlers if isinstance(h, urllib.request.ProxyHandler)
    ]
    cookie_handlers = [
        h for h in opener.handlers if isinstance(h, urllib.request.HTTPCookieProcessor)
    ]
    assert proxy_handlers and proxy_handlers[0].proxies["http"].startswith(
        "http://alice:"
    )
    assert cookie_handlers and cookie_handlers[0].cookiejar is jar


def test_proxy_settings_empty_means_direct_without_system_proxy():
    proxy = ProxySettings.from_env({})
    assert proxy.enabled is False
    assert "直连" in proxy.describe()
    opener = proxy.build_opener()
    # 空代理快照不会注入 ProxyHandler，因此也不会回落到注册表系统代理。
    assert not any(
        isinstance(h, urllib.request.ProxyHandler) for h in opener.handlers
    )


def test_settings_proxy_status_redacts_password(tmp_path, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://bob:topsecret@10.0.0.1:8443")
    db = Database(tmp_path / "app.db")
    config = AppConfig.from_base_dir(tmp_path)
    service = SettingsService(db, config)
    text = service.proxy_status()
    assert "10.0.0.1:8443" in text
    assert "topsecret" not in text
    assert "bob" not in text


# ---------------------------------------------------------------------------
# 数据目录
# ---------------------------------------------------------------------------
def test_resolve_base_dir_precedence_and_stability(tmp_path, monkeypatch):
    override, source = resolve_base_dir({"DLR_DATA_DIR": str(tmp_path)})
    assert override == tmp_path
    assert source == "环境变量 DLR_DATA_DIR"

    monkeypatch.chdir(tmp_path)
    first, first_source = resolve_base_dir({})
    second, second_source = resolve_base_dir({})
    assert first == second == tmp_path
    assert first_source == second_source == "当前工作目录"


def test_resolve_base_dir_frozen_uses_executable_dir(tmp_path, monkeypatch):
    exe = tmp_path / "app" / "DouyinLiveRecorder.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))

    base, source = resolve_base_dir({})
    assert base == exe.parent
    assert source == "程序所在目录"


def test_settings_data_dir_description_includes_source(tmp_path):
    db = Database(tmp_path / "app.db")
    config = AppConfig.from_base_dir(tmp_path, source="显式指定")
    service = SettingsService(db, config)
    text = service.data_dir_description()
    assert str(tmp_path / "data") in text
    assert "显式指定" in text


# ---------------------------------------------------------------------------
# 原有能力不受影响
# ---------------------------------------------------------------------------
def test_user_profile_recognition_unaffected():
    assert is_user_profile_input(PROFILE_URL)
    assert extract_user_sec_uid(PROFILE_URL) == SEC_UID


def test_live_room_url_still_accepted(tmp_path, qt_app):
    class StubParser(DouyinParser):
        pass

    db = Database(tmp_path / "app.db")
    service = MonitorService(db, StubParser(), monitor_interval_s=3600)
    try:
        rid, error = service.resolve_web_rid("https://live.douyin.com/123456789")
        assert (rid, error) == ("123456789", "")
    finally:
        service.shutdown()
