"""抖音用户主页解析：sec_uid → 公开资料（昵称/抖音号/room_id/直播状态）。

设计原则（本轮硬性要求）：**匿名优先**。

- 第一层使用公开资料接口
  ``https://www.iesdouyin.com/web/api/v2/user/info/?sec_uid=...``，
  实测无需登录即可返回 ``nickname`` / ``unique_id`` / ``short_id``；
- 随后依次尝试上游 v4.0.7 的分享页正则、网页主页内嵌 JSON、签名资料接口；
- Cookie 仅作为可选增强：匿名结果不完整时再用 Cookie 重试一遍；
  Cookie 无效时不影响匿名结果，也不代表主页链接无效；
- 单层失败按 ``risk_control`` / ``network_error`` / ``not_visible`` /
  ``api_error`` 分类，绝不把“未开播”或“风控挑战页”判定为主页无效；
- 返回的 :class:`UserProfile` 保留已取得的全部身份字段，并显式列出缺失字段。
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import quote, urlencode, urlparse

from ..domain.models import extract_user_sec_uid
from ..infrastructure.http_client import HttpClient
from ..infrastructure.proxy import ProxySettings
from .engine.ab_sign import ab_sign
from .engine.douyin import _DEFAULT_COOKIE as _ANON_COOKIE

logger = logging.getLogger(__name__)

_MOBILE_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 11; SAMSUNG SM-G973U) AppleWebKit/537.36 "
    "(KHTML, like Gecko) SamsungBrowser/14.2 Chrome/87.0.4280.141 "
    "Mobile Safari/537.36"
)
_DESKTOP_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_ACCEPT_LANGUAGE = "zh-CN,zh;q=0.9,en;q=0.8"

_IES_PROFILE_API = "https://www.iesdouyin.com/web/api/v2/user/info/"
_SHARE_PROFILE_URL = "https://www.iesdouyin.com/share/user/{sec_uid}"
_WEB_PROFILE_URL = "https://www.douyin.com/user/{sec_uid}"
_PROFILE_API = "https://www.douyin.com/aweme/v1/web/user/profile/other/"

# 上游 v4.0.7 的提取规则（原样保留）。
_UPSTREAM_UNIQUE_ID_RE = re.compile(r'unique_id":"(.*?)","verification_type')
_WEB_UNIQUE_ID_RE = re.compile(r'"unique_id":"([A-Za-z0-9_.-]{1,64})"')
_WEB_SHORT_ID_RE = re.compile(r'"short_id":"([0-9]{1,32})"')

# 抖音安全验证中间页特征；命中即判定风控，不代表主页不存在。
_CHALLENGE_MARKERS = (
    "_$jsvmprt",
    "__ac_nonce",
    "captcha",
    "验证码中间页",
    "sec_sdk_build",
)

KIND_OK = "ok"
KIND_RISK_CONTROL = "risk_control"
KIND_NETWORK = "network_error"
KIND_NOT_VISIBLE = "not_visible"
KIND_API_ERROR = "api_error"

_KIND_TEXT = {
    KIND_OK: "资料可公开访问",
    KIND_RISK_CONTROL: "触发平台风控验证",
    KIND_NETWORK: "网络请求失败",
    KIND_NOT_VISIBLE: "资料不可见或不存在",
    KIND_API_ERROR: "接口返回异常",
}

_FAILURE_HINT = (
    "用户主页解析失败：未能取得可监控的抖音号（unique_id/short_id）。"
    "注意：主播未开播不代表用户主页链接无效；网络或风控失败可稍后重试，"
    "也可以在设置中配置有效的抖音 Cookie 作为增强手段（非必需）。"
)


class UserProfileError(ValueError):
    """无法从输入中识别主页，或未能取得任何可监控标识；不代表链接无效。"""


class _LayerError(Exception):
    """单层解析失败，携带分类与可读原因（不含 Cookie 内容）。"""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


class _TransportFailure(Exception):
    """单层请求传输失败，供分层策略继续尝试下一层。"""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass
class UserProfile:
    """一次主页解析得到的公开资料快照。"""

    sec_uid: str
    nickname: str = ""
    unique_id: str = ""
    short_id: str = ""
    web_rid: str = ""
    room_id: str = ""
    live_status: Optional[int] = None
    live_url: str = ""
    source: str = ""
    cookie_used: bool = False
    missing_fields: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    kind: str = KIND_OK

    @property
    def is_live(self) -> Optional[bool]:
        if self.live_status is None:
            return None
        return self.live_status == 2

    @property
    def fallback_name(self) -> str:
        """昵称缺失时的显式备用名称；含 sec_uid 片段以区分不同主播。"""
        suffix = self.sec_uid[-6:] if self.sec_uid else "unknown"
        return f"未识别昵称_{suffix}"

    @property
    def display_name(self) -> str:
        return self.nickname or self.fallback_name

    def live_state_text(self) -> str:
        if self.live_status is None:
            return "直播状态未知"
        return "直播中" if self.live_status == 2 else "未开播"

    def describe(self) -> str:
        """面向界面的简要说明（不回显 Cookie）。"""
        parts = [f"昵称={self.nickname or '未取得'}"]
        parts.append(f"抖音号={self.web_rid or '未取得'}")
        parts.append(self.live_state_text())
        if self.kind != KIND_OK:
            parts.append(_KIND_TEXT.get(self.kind, self.kind))
        return "，".join(parts)


@dataclass
class _Accumulator:
    sec_uid: str
    nickname: str = ""
    unique_id: str = ""
    short_id: str = ""
    source: str = ""
    cookie_used: bool = False
    kinds: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def web_rid(self) -> str:
        return self.unique_id or self.short_id

    @property
    def complete(self) -> bool:
        return bool(self.web_rid and self.nickname)

    def merge(self, data: dict, source: str) -> None:
        nickname = str(data.get("nickname") or "").strip()
        unique_id = str(data.get("unique_id") or "").strip()
        short_id = str(data.get("short_id") or "").strip()
        if short_id in ("0", "-1"):
            short_id = ""
        if nickname and not self.nickname:
            self.nickname = nickname
        if unique_id and not self.unique_id:
            self.unique_id = unique_id
        if short_id and not self.short_id:
            self.short_id = short_id
        if (nickname or unique_id or short_id) and not self.source:
            self.source = source

    def record_failure(self, kind: str, message: str) -> None:
        if kind not in self.kinds:
            self.kinds.append(kind)
        self.errors.append(message)


def construct_live_url(web_rid: str) -> str:
    """由抖音号构造直播间地址（对应上游 spider.py 的 /user/ 分支）。"""
    return f"https://live.douyin.com/{(web_rid or '').strip()}"


def _headers(user_agent: str, cookie: Optional[str], *, html: bool) -> dict[str, str]:
    headers = {
        "User-Agent": user_agent,
        "Accept-Language": _ACCEPT_LANGUAGE,
        "Referer": "https://www.douyin.com/",
        # 用户 Cookie 优先；没有时沿用上游公开代码中的匿名 ttwid（非用户凭据）。
        "Cookie": (cookie or "").strip() or _ANON_COOKIE,
    }
    if html:
        headers["Accept"] = (
            "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        )
    else:
        headers["Accept"] = "application/json, text/plain, */*"
    return headers


def _request_text(
    http_client: HttpClient,
    url: str,
    headers: dict[str, str],
    timeout_s: float,
) -> str:
    resp = http_client.get(url, headers=headers, timeout=timeout_s)
    if resp.is_transport_error:
        raise _TransportFailure(KIND_NETWORK, f"{resp.error_kind}: {resp.error_message}")
    if resp.status != 200:
        if resp.status in (403, 429, 444, 561):
            raise _TransportFailure(KIND_RISK_CONTROL, f"HTTP {resp.status}")
        if resp.status in (404, 410):
            raise _TransportFailure(KIND_NOT_VISIBLE, f"HTTP {resp.status}")
        raise _TransportFailure(KIND_API_ERROR, f"HTTP {resp.status}")
    return resp.body.decode("utf-8", "replace") if resp.body else ""


def _looks_like_challenge(text: str) -> bool:
    lowered = (text or "").lower()
    return any(marker.lower() in lowered for marker in _CHALLENGE_MARKERS)


def _json_payload(text: str) -> Optional[dict]:
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None


def _from_ies_user_info(
    http_client: HttpClient, sec_uid: str, cookie: Optional[str], timeout_s: float
) -> dict:
    """公开资料接口：匿名可用，返回 nickname / unique_id / short_id。"""
    url = f"{_IES_PROFILE_API}?{urlencode({'sec_uid': sec_uid})}"
    text = _request_text(
        http_client, url, _headers(_DESKTOP_USER_AGENT, cookie, html=False), timeout_s
    )
    payload = _json_payload(text)
    if payload is None:
        if _looks_like_challenge(text):
            raise _LayerError(KIND_RISK_CONTROL, "公开资料接口返回风控验证页")
        raise _LayerError(KIND_API_ERROR, "公开资料接口返回非 JSON")
    status_code = payload.get("status_code")
    info = payload.get("user_info")
    if not isinstance(info, dict):
        if status_code not in (0, None):
            raise _LayerError(KIND_API_ERROR, f"公开资料接口状态码 {status_code}")
        raise _LayerError(KIND_NOT_VISIBLE, "公开资料接口未返回用户资料")
    returned = str(info.get("sec_uid") or "").strip()
    if returned and returned != sec_uid:
        # 防止把其他主播资料挂到当前 sec_uid 上。
        raise _LayerError(KIND_API_ERROR, "公开资料接口返回了其他用户的资料")
    return {
        "nickname": info.get("nickname"),
        "unique_id": info.get("unique_id"),
        "short_id": info.get("short_id"),
    }


def _from_upstream_share(
    http_client: HttpClient, sec_uid: str, cookie: Optional[str], timeout_s: float
) -> dict:
    """上游 v4.0.7 主路径：分享页 + unique_id 正则。"""
    url = _SHARE_PROFILE_URL.format(sec_uid=quote(sec_uid, safe=""))
    text = _request_text(
        http_client, url, _headers(_MOBILE_USER_AGENT, cookie, html=True), timeout_s
    )
    if _looks_like_challenge(text):
        raise _LayerError(KIND_RISK_CONTROL, "分享页返回风控验证页")
    for value in reversed(_UPSTREAM_UNIQUE_ID_RE.findall(text)):
        value = value.strip()
        if value:
            return {"unique_id": value}
    raise _LayerError(KIND_NOT_VISIBLE, "分享页未包含抖音号")


def _from_web_profile(
    http_client: HttpClient, sec_uid: str, cookie: Optional[str], timeout_s: float
) -> dict:
    """网页主页内嵌 JSON：unique_id 为空时回退 short_id。"""
    url = _WEB_PROFILE_URL.format(sec_uid=quote(sec_uid, safe=""))
    text = _request_text(
        http_client, url, _headers(_DESKTOP_USER_AGENT, cookie, html=True), timeout_s
    )
    if _looks_like_challenge(text):
        raise _LayerError(KIND_RISK_CONTROL, "网页主页返回风控验证页")
    data: dict = {}
    match = _WEB_UNIQUE_ID_RE.search(text)
    if match and match.group(1).strip():
        data["unique_id"] = match.group(1).strip()
    match = _WEB_SHORT_ID_RE.search(text)
    if match and match.group(1).strip():
        data["short_id"] = match.group(1).strip()
    if not data:
        raise _LayerError(KIND_NOT_VISIBLE, "网页主页未包含抖音号")
    return data


def _from_profile_api(
    http_client: HttpClient, sec_uid: str, cookie: Optional[str], timeout_s: float
) -> dict:
    """签名资料接口：user.nickname / unique_id / short_id。"""
    params = {
        "device_platform": "webapp",
        "aid": "6383",
        "channel": "channel_pc_web",
        "sec_user_id": sec_uid,
        "publish_video_strategy_type": "2",
        "update_version_code": "170400",
        "pc_client_type": "1",
        "version_code": "170400",
        "version_name": "17.4.0",
        "cookie_enabled": "true",
        "screen_width": "1536",
        "screen_height": "864",
        "browser_language": "zh-CN",
        "browser_platform": "Win32",
        "browser_name": "Chrome",
        "browser_version": "124.0.0.0",
        "browser_online": "true",
        "engine_name": "Blink",
        "engine_version": "124.0.0.0",
        "os_name": "Windows",
        "os_version": "10",
        "cpu_core_num": "8",
        "device_memory": "8",
        "platform": "PC",
        "downlink": "10",
        "effective_type": "4g",
        "round_trip_time": "50",
        "msToken": "",
    }
    api = f"{_PROFILE_API}?{urlencode(params)}"
    signed = api + "&a_bogus=" + ab_sign(urlparse(api).query, _DESKTOP_USER_AGENT)
    text = _request_text(
        http_client, signed, _headers(_DESKTOP_USER_AGENT, cookie, html=False), timeout_s
    )
    payload = _json_payload(text)
    if payload is None:
        if not text.strip():
            raise _LayerError(KIND_RISK_CONTROL, "签名资料接口返回空响应")
        if _looks_like_challenge(text):
            raise _LayerError(KIND_RISK_CONTROL, "签名资料接口返回风控验证页")
        raise _LayerError(KIND_API_ERROR, "签名资料接口返回非 JSON")
    user = payload.get("user")
    if not isinstance(user, dict):
        raise _LayerError(KIND_NOT_VISIBLE, "签名资料接口未返回用户资料")
    returned = str(user.get("sec_uid") or "").strip()
    if returned and returned != sec_uid:
        raise _LayerError(KIND_API_ERROR, "签名资料接口返回了其他用户的资料")
    return {
        "nickname": user.get("nickname"),
        "unique_id": user.get("unique_id"),
        "short_id": user.get("short_id"),
    }


_STRATEGIES = (
    ("ies_user_info", _from_ies_user_info),
    ("upstream_share", _from_upstream_share),
    ("web_profile", _from_web_profile),
    ("profile_api", _from_profile_api),
)


def _run_pass(
    acc: _Accumulator,
    *,
    http_client: HttpClient,
    cookie: Optional[str],
    timeout_s: float,
    label: str,
) -> None:
    """执行一轮分层解析；单层失败只记录分类，不影响其他层。"""
    # 分层解析共享一个总预算，避免界面在多层网络超时下长时间无响应。
    deadline = time.monotonic() + max(float(timeout_s), 1.0)
    for name, strategy in _STRATEGIES:
        if acc.complete:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            acc.record_failure(KIND_NETWORK, f"{label}{name}: 总超时")
            continue
        try:
            data = strategy(http_client, acc.sec_uid, cookie, remaining)
        except _LayerError as exc:
            acc.record_failure(exc.kind, f"{label}{name}: {exc}")
            logger.info(
                "用户主页解析层失败 source=%s sec_uid=%s kind=%s：%s",
                name,
                acc.sec_uid,
                exc.kind,
                exc,
            )
            continue
        except _TransportFailure as exc:
            acc.record_failure(exc.kind, f"{label}{name}: {exc}")
            logger.info(
                "用户主页解析层失败 source=%s sec_uid=%s kind=%s：%s",
                name,
                acc.sec_uid,
                exc.kind,
                exc,
            )
            continue
        except Exception:  # noqa: BLE001 - 单层异常不阻断其他策略
            acc.record_failure(KIND_API_ERROR, f"{label}{name}: 请求异常")
            logger.warning(
                "用户主页解析层异常 source=%s sec_uid=%s", name, acc.sec_uid, exc_info=True
            )
            continue
        if data:
            acc.merge(data, name)
            logger.info(
                "用户主页解析层成功 source=%s sec_uid=%s nickname=%s web_rid=%s",
                name,
                acc.sec_uid,
                acc.nickname or "-",
                acc.web_rid or "-",
            )


def _probe_live(
    web_rid: str,
    *,
    cookie: Optional[str],
    timeout_s: float,
    proxy: Optional[ProxySettings],
) -> tuple[Optional[int], str, str, str]:
    """查询公开直播状态与 room_id；失败只返回分类，不影响主页解析结果。"""
    from .engine.douyin import (
        EngineError,
        RiskControlError,
        RoomUnavailableError,
        fetch_room_data,
    )

    try:
        data = fetch_room_data(
            web_rid, cookie=cookie, timeout_s=timeout_s, proxy=proxy
        )
    except RiskControlError as exc:
        return None, "", KIND_RISK_CONTROL, str(exc)
    except RoomUnavailableError as exc:
        return None, "", KIND_NOT_VISIBLE, str(exc)
    except EngineError as exc:
        return None, "", KIND_NETWORK, str(exc)
    except Exception as exc:  # noqa: BLE001 - 直播探测失败不能使主页解析失败
        return None, "", KIND_API_ERROR, str(exc)
    status: Optional[int] = None
    try:
        status = int(data.get("status"))
    except (TypeError, ValueError):
        status = None
    room_id = str(
        data.get("id_str") or data.get("roomId") or data.get("id") or ""
    ).strip()
    return status, room_id, KIND_OK, ""


def resolve_user_profile(
    value: str,
    *,
    http_client: HttpClient,
    cookie: Optional[str] = None,
    timeout_s: float = 10.0,
    proxy: Optional[ProxySettings] = None,
    probe_live: bool = True,
) -> UserProfile:
    """把用户主页链接解析为公开资料快照（匿名优先）。

    - 未配置 Cookie：仅走匿名路径；
    - 配置了 Cookie：先匿名解析，资料不完整时再用 Cookie 重试；
    - 无法取得可监控标识时不抛异常，返回带 ``missing_fields``/``kind`` 的快照，
      由调用方决定提示与后续动作（未开播永远不会被判定为无效主页）。
    """
    sec_uid = extract_user_sec_uid(value)
    if not sec_uid:
        raise UserProfileError(
            "无法从链接中识别用户主页 sec_uid；"
            "请粘贴 www.douyin.com/user/... 形式的地址"
        )
    acc = _Accumulator(sec_uid=sec_uid)
    _run_pass(
        acc,
        http_client=http_client,
        cookie=None,
        timeout_s=timeout_s,
        label="匿名/",
    )
    if cookie and not acc.complete:
        acc.cookie_used = True
        _run_pass(
            acc,
            http_client=http_client,
            cookie=cookie,
            timeout_s=timeout_s,
            label="Cookie/",
        )

    web_rid = acc.web_rid
    profile = UserProfile(
        sec_uid=sec_uid,
        nickname=acc.nickname,
        unique_id=acc.unique_id,
        short_id=acc.short_id,
        web_rid=web_rid,
        live_url=construct_live_url(web_rid) if web_rid else "",
        source=acc.source,
        cookie_used=acc.cookie_used,
        errors=tuple(acc.errors),
    )

    if probe_live and web_rid:
        status, room_id, kind, error = _probe_live(
            web_rid, cookie=None, timeout_s=timeout_s, proxy=proxy
        )
        # 匿名探测失败且用户配置了 Cookie 时，再用 Cookie 增强一次。
        if (status is None or not room_id) and cookie:
            status2, room_id2, kind2, error2 = _probe_live(
                web_rid, cookie=cookie, timeout_s=timeout_s, proxy=proxy
            )
            profile.cookie_used = True
            if status2 is not None:
                status, kind = status2, kind2
            if room_id2:
                room_id = room_id2
            if status is not None or room_id:
                error = ""
        profile.live_status = status
        profile.room_id = room_id
        if status is None and kind != KIND_OK:
            acc.record_failure(kind, f"直播状态探测: {error}")

    missing: list[str] = []
    if not profile.nickname:
        missing.append("nickname")
    if not profile.unique_id:
        missing.append("unique_id")
    if not profile.short_id:
        missing.append("short_id")
    if not profile.web_rid:
        missing.append("web_rid")
    if not profile.room_id:
        missing.append("room_id")
    if profile.live_status is None:
        missing.append("live_status")
    profile.missing_fields = tuple(missing)

    if profile.web_rid or profile.nickname:
        # 只要拿到 sec_uid + 任一公开资料，就认为主页可访问；缺失字段单独列出。
        profile.kind = KIND_OK
        profile.errors = tuple(acc.errors)
    else:
        profile.kind = _pick_kind(acc.kinds)
        profile.errors = tuple(acc.errors)
        logger.warning(
            "用户主页未取得公开资料 sec_uid=%s kind=%s 各层结果=%s",
            sec_uid,
            profile.kind,
            "；".join(acc.errors),
        )
    logger.info(
        "用户主页解析完成 sec_uid=%s nickname=%s web_rid=%s room_id=%s "
        "live_status=%s missing=%s cookie_used=%s",
        sec_uid,
        profile.nickname or "-",
        profile.web_rid or "-",
        profile.room_id or "-",
        profile.live_status,
        ",".join(profile.missing_fields) or "-",
        profile.cookie_used,
    )
    return profile


def resolve_user_by_identifier(
    identifier: str,
    *,
    kind: str,
    http_client: HttpClient,
    cookie: Optional[str] = None,
    timeout_s: float = 10.0,
    proxy: Optional[ProxySettings] = None,
    probe_live: bool = True,
) -> UserProfile:
    """按抖音号（unique_id）或 UID 反查公开资料。

    - 抖音号与 UID 是两类不同标识，查询参数分别为 ``unique_id`` / ``uid``；
    - 平台没有稳定的免登录反查接口：接口未返回用户资料时抛出
      :class:`UserProfileError` 并说明能力边界，不猜测 sec_uid；
    - 返回的 sec_uid 必须来自接口真实响应，绝不把输入标识直接当作 sec_uid。
    """
    text = (identifier or "").strip()
    if not text:
        raise UserProfileError("抖音号 / UID 不能为空")
    if kind not in ("unique_id", "uid"):
        raise ValueError(f"未知标识类型: {kind!r}")
    label = "抖音号" if kind == "unique_id" else "UID"
    url = f"{_IES_PROFILE_API}?{urlencode({kind: text})}"
    try:
        body = _request_text(
            http_client,
            url,
            _headers(_DESKTOP_USER_AGENT, cookie, html=False),
            timeout_s,
        )
    except _TransportFailure as exc:
        reason = _KIND_TEXT.get(exc.kind, exc.kind)
        raise UserProfileError(f"按{label}反查失败：{reason}（{exc}）") from exc

    payload = _json_payload(body)
    if payload is None:
        if _looks_like_challenge(body):
            raise UserProfileError(
                f"按{label}反查失败：平台返回风控验证页；请稍后重试或粘贴主播主页链接"
            )
        raise UserProfileError(
            f"按{label}反查失败：接口返回非 JSON；平台可能要求登录或搜索签名"
        )
    info = payload.get("user_info")
    if not isinstance(info, dict):
        raise UserProfileError(
            f"平台未返回该{label}对应的用户资料（可能需要登录或搜索接口签名）；"
            "请改用主播主页链接或 sec_uid"
        )
    sec_uid = str(info.get("sec_uid") or "").strip()
    if not sec_uid:
        raise UserProfileError(
            f"平台返回的用户资料缺少 sec_uid，无法建立{label}与主播的可靠映射；"
            "请改用主播主页链接"
        )
    unique_id = str(info.get("unique_id") or "").strip()
    short_id = str(info.get("short_id") or "").strip()
    if short_id in ("0", "-1"):
        short_id = ""
    if kind == "unique_id":
        returned = unique_id or short_id
        if returned and returned.lower() != text.lower():
            raise UserProfileError(
                f"接口返回的抖音号（{returned}）与输入（{text}）不一致，已放弃采用"
            )
    else:
        returned_uid = str(info.get("uid") or info.get("uid_str") or "").strip()
        if returned_uid and returned_uid != text:
            raise UserProfileError(
                f"接口返回的 UID（{returned_uid}）与输入（{text}）不一致，已放弃采用"
            )

    web_rid = unique_id or short_id
    profile = UserProfile(
        sec_uid=sec_uid,
        nickname=str(info.get("nickname") or "").strip(),
        unique_id=unique_id,
        short_id=short_id,
        web_rid=web_rid,
        live_url=construct_live_url(web_rid) if web_rid else "",
        source=f"{kind}_lookup",
    )
    if probe_live and web_rid:
        status, room_id, kind_name, error = _probe_live(
            web_rid, cookie=cookie, timeout_s=timeout_s, proxy=proxy
        )
        profile.live_status = status
        profile.room_id = room_id
        profile.cookie_used = bool(cookie)
        if status is None and kind_name != KIND_OK:
            profile.errors = (f"直播状态探测: {error}",)

    missing: list[str] = []
    if not profile.nickname:
        missing.append("nickname")
    if not profile.unique_id:
        missing.append("unique_id")
    if not profile.short_id:
        missing.append("short_id")
    if not profile.web_rid:
        missing.append("web_rid")
    if not profile.room_id:
        missing.append("room_id")
    if profile.live_status is None:
        missing.append("live_status")
    profile.missing_fields = tuple(missing)
    logger.info(
        "按%s反查完成 %s=%s sec_uid=%s 昵称=%s 抖音号=%s 缺失=%s",
        label,
        kind,
        text,
        sec_uid,
        profile.nickname or "-",
        profile.web_rid or "-",
        ",".join(missing) or "-",
    )
    return profile


def _pick_kind(kinds: list[str]) -> str:
    # “资料不可见”常见于回退层 404，优先级最低；其余按可诊断性排序。
    for kind in (KIND_RISK_CONTROL, KIND_API_ERROR, KIND_NETWORK, KIND_NOT_VISIBLE):
        if kind in kinds:
            return kind
    return KIND_API_ERROR


def describe_kind(kind: str) -> str:
    return _KIND_TEXT.get(kind, kind)


__all__ = [
    "KIND_API_ERROR",
    "KIND_NETWORK",
    "KIND_NOT_VISIBLE",
    "KIND_OK",
    "KIND_RISK_CONTROL",
    "UserProfile",
    "UserProfileError",
    "construct_live_url",
    "describe_kind",
    "resolve_user_by_identifier",
    "resolve_user_profile",
]
