"""代理配置：仅从环境变量读取，urllib 与 httpx 共用同一份配置。

支持来源：``HTTP_PROXY`` / ``HTTPS_PROXY`` / ``ALL_PROXY`` / ``NO_PROXY``
（大小写均可）。不支持 Windows WinINET 系统代理；需要代理时请在启动环境
中设置上述变量，避免出现“主页解析走代理、直播间查询直连”的不一致。

日志与界面描述会移除认证信息，绝不输出代理密码。
"""
from __future__ import annotations

import os
import urllib.request
from dataclasses import dataclass, field
from typing import Mapping, Optional
from urllib.parse import urlsplit

_ENV_KEYS = {
    "http": ("HTTP_PROXY", "http_proxy"),
    "https": ("HTTPS_PROXY", "https_proxy"),
    "all": ("ALL_PROXY", "all_proxy"),
}


def _first_env(environ: Mapping[str, str], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = (environ.get(key) or "").strip()
        if value:
            return value
    return ""


def redact_proxy_url(value: str) -> str:
    """返回不含用户名/密码的代理描述。"""
    text = (value or "").strip()
    if not text:
        return ""
    has_auth = "@" in text
    if "://" not in text:
        host = text.rsplit("@", 1)[-1]
        return host + ("（含认证）" if has_auth else "")
    try:
        parts = urlsplit(text)
    except ValueError:
        return "<无法解析>"
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    result = f"{parts.scheme}://{host}" if parts.scheme else host
    return result + ("（含认证）" if parts.username or parts.password else "")


@dataclass(frozen=True)
class ProxySettings:
    """一次运行内共享的代理快照。

    只读取环境变量，不读取 WinINET。``build_opener`` 会把该快照显式传给
    urllib，避免 urllib 在 Windows 上自动读取注册表代理；httpx 侧使用
    ``trust_env=True``，与同一组环境变量保持一致。
    """

    proxies: Mapping[str, str] = field(default_factory=dict)
    source: str = "环境变量"

    @classmethod
    def from_env(cls, environ: Optional[Mapping[str, str]] = None) -> "ProxySettings":
        env = os.environ if environ is None else environ
        proxies: dict[str, str] = {}
        for scheme, keys in _ENV_KEYS.items():
            value = _first_env(env, keys)
            if value:
                proxies[scheme] = value
        no_proxy = _first_env(env, ("NO_PROXY", "no_proxy"))
        if no_proxy:
            proxies["no"] = no_proxy
        return cls(proxies=proxies)

    @property
    def enabled(self) -> bool:
        return any(key in self.proxies for key in ("http", "https", "all"))

    @property
    def trust_env(self) -> bool:
        """httpx 侧策略：只认环境变量，不读取系统代理。"""
        return True

    def describe(self) -> str:
        if not self.enabled:
            return "未配置（直连；仅支持环境变量代理，不支持系统代理）"
        parts = []
        for key in ("http", "https", "all"):
            if key in self.proxies:
                parts.append(f"{key}={redact_proxy_url(self.proxies[key])}")
        if "no" in self.proxies:
            parts.append(f"no_proxy={self.proxies['no']}")
        return "环境变量代理：" + "；".join(parts)

    def build_opener(
        self, cookie_jar: Optional[object] = None
    ) -> urllib.request.OpenerDirector:
        """构建带固定代理快照的 urllib opener；空快照表示强制直连。"""
        handlers: list[object] = [urllib.request.ProxyHandler(dict(self.proxies))]
        if cookie_jar is not None:
            handlers.append(urllib.request.HTTPCookieProcessor(cookie_jar))
        return urllib.request.build_opener(*handlers)


__all__ = ["ProxySettings", "redact_proxy_url"]
