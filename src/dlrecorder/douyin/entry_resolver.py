"""抖音统一入口识别与解析。

把用户粘贴的任意抖音入口（App 分享短链、完整分享文案、网页直播间、
主播主页、推荐页、搜索页、抖音号、UID、sec_uid、纯数字房间号）归一化
为可监控的资源候选。

分层设计：

1. 输入预处理：清理不可见字符、提取链接、去掉尾部标点；
2. 类型识别：识别 13 种入口，严格区分抖音号 / UID / sec_uid / web_rid；
3. 短链展开：限制跳转次数、校验每一跳域名、拒绝内网/IP 直连；
4. 资源解析：调用现有主页解析、房间探测、标识反查；
5. 结果标准化：统一的 ``EntryResult`` / ``EntryCandidate``；
6. 添加适配：由上层（MonitorService / GUI）接入现有监控流程。

本模块不直接访问数据库、不修改 Qt 控件，所有网络能力通过注入的回调提供，
便于离线测试。
"""
from __future__ import annotations

import ipaddress
import logging
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit, urlunsplit

from ..domain.models import extract_user_sec_uid
from ..infrastructure.proxy import ProxySettings
from .parser import RoomProbe

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 入口类型
# ---------------------------------------------------------------------------
class EntryKind(str, Enum):
    """13 种入口 + 未知。"""

    LIVE_SHORT_LINK = "live_short_link"              # 1. v.douyin.com 直播短链
    LIVE_SHARE_TEXT = "live_share_text"              # 2. 完整直播分享文案
    LIVE_SHARE_CARD = "live_share_card"              # 3. 分享卡片文本
    LIVE_PAGE = "live_page"                          # 4. live.douyin.com/<数字>
    LIVE_PAGE_WWW = "live_page_www"                  # 5. www.douyin.com/live/<数字>
    LIVE_PAGE_FOLLOW = "live_page_follow"            # 6. www.douyin.com/follow/live/<数字>
    LIVE_REFLOW_PAGE = "live_reflow_page"            # 短链真实落地页（webcast.amemv.com/reflow）
    USER_PROFILE_URL = "user_profile_url"            # 7. 主播主页 URL
    USER_PROFILE_SHORT_LINK = "user_profile_short"   # 8. 主播主页 App 分享短链
    LIVE_RECOMMEND_PAGE = "live_recommend_page"      # 9. 直播推荐页
    LIVE_SEARCH_PAGE = "live_search_page"            # 10. 直播搜索页
    DOUYIN_ID = "douyin_id"                          # 11. 抖音号
    UID = "uid"                                      # 12a. UID
    SEC_UID = "sec_uid"                              # 12b. sec_uid
    ROOM_ID = "room_id"                              # 13. 纯数字直播间 ID
    UNKNOWN = "unknown"


ENTRY_KIND_LABELS: dict[EntryKind, str] = {
    EntryKind.LIVE_SHORT_LINK: "抖音直播分享短链",
    EntryKind.LIVE_SHARE_TEXT: "抖音直播分享文案",
    EntryKind.LIVE_SHARE_CARD: "抖音分享卡片文本",
    EntryKind.LIVE_PAGE: "抖音直播间网页（live.douyin.com）",
    EntryKind.LIVE_PAGE_WWW: "抖音直播间网页（/live/）",
    EntryKind.LIVE_PAGE_FOLLOW: "抖音关注页直播间网页（/follow/live/）",
    EntryKind.LIVE_REFLOW_PAGE: "抖音直播分享落地页",
    EntryKind.USER_PROFILE_URL: "抖音主播主页链接",
    EntryKind.USER_PROFILE_SHORT_LINK: "抖音主播主页分享短链",
    EntryKind.LIVE_RECOMMEND_PAGE: "抖音直播推荐页",
    EntryKind.LIVE_SEARCH_PAGE: "抖音直播搜索页",
    EntryKind.DOUYIN_ID: "抖音号",
    EntryKind.UID: "主播 UID",
    EntryKind.SEC_UID: "主播 sec_uid",
    EntryKind.ROOM_ID: "纯数字直播间 ID",
    EntryKind.UNKNOWN: "未识别入口",
}

STATUS_OK = "ok"
STATUS_NEED_SELECTION = "need_selection"
STATUS_UNVERIFIED = "unverified"
STATUS_LIMITED = "limited"
STATUS_ERROR = "error"

STATUS_LABELS = {
    STATUS_OK: "识别成功",
    STATUS_NEED_SELECTION: "需要选择目标",
    STATUS_UNVERIFIED: "已识别，未能在线确认",
    STATUS_LIMITED: "受平台限制",
    STATUS_ERROR: "识别失败",
}


def kind_label(kind: EntryKind) -> str:
    return ENTRY_KIND_LABELS.get(kind, kind.value)


# ---------------------------------------------------------------------------
# 结果数据结构
# ---------------------------------------------------------------------------
@dataclass
class EntryCandidate:
    """一个可添加的主播/直播间资源。"""

    kind: EntryKind
    web_rid: str = ""
    sec_uid: str = ""
    unique_id: str = ""
    short_id: str = ""
    nickname: str = ""
    room_id: str = ""
    live_status: Optional[int] = None
    title: str = ""
    source_url: str = ""
    verified: bool = False
    warnings: tuple[str, ...] = ()

    @property
    def is_monitorable(self) -> bool:
        return bool(self.web_rid)

    @property
    def is_addable(self) -> bool:
        """纯数字房间号必须经过真实接口确认后才允许直接添加。"""
        if not self.is_monitorable:
            return False
        if self.kind == EntryKind.ROOM_ID and not self.verified:
            return False
        return True

    @property
    def live_state_text(self) -> str:
        if self.live_status is None:
            return "直播状态未知"
        return "直播中" if self.live_status == 2 else "未开播"

    @property
    def display_name(self) -> str:
        if self.nickname:
            return self.nickname
        if self.unique_id:
            return self.unique_id
        return self.web_rid

    def label(self) -> str:
        """供候选下拉框展示的一行文字。"""
        parts = [kind_label(self.kind)]
        name = self.display_name
        if name:
            parts.append(name)
        if self.web_rid:
            parts.append(f"房间号 {self.web_rid}")
        elif self.sec_uid:
            parts.append(f"sec_uid {self.sec_uid[:10]}…")
        parts.append(self.live_state_text)
        return " · ".join(parts)


@dataclass
class EntryResult:
    """统一识别结果。"""

    kind: EntryKind
    status: str
    candidates: list[EntryCandidate] = field(default_factory=list)
    raw_input: str = ""
    urls: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    suggestion: str = ""

    @property
    def primary(self) -> Optional[EntryCandidate]:
        return self.candidates[0] if self.candidates else None

    @property
    def is_addable(self) -> bool:
        primary = self.primary
        return primary is not None and primary.is_addable

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status)


@dataclass(frozen=True)
class PreprocessedInput:
    raw: str
    cleaned: str
    urls: tuple[str, ...]

    @property
    def is_share_text(self) -> bool:
        if not self.urls:
            return False
        remainder = self.cleaned
        for url in self.urls:
            remainder = remainder.replace(url, "")
        return bool(remainder.strip(" \t\r\n-—|,，。;；:："))


@dataclass(frozen=True)
class UrlInfo:
    kind: EntryKind
    host: str
    web_rid: str = ""
    sec_uid: str = ""
    room_id: str = ""
    keyword: str = ""
    is_short: bool = False


@dataclass(frozen=True)
class ExpansionResult:
    """短链展开结果。``error`` 非空表示失败。"""

    url: str = ""
    hops: tuple[str, ...] = ()
    status: Optional[int] = None
    error_kind: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error and bool(self.url)


# ---------------------------------------------------------------------------
# URL 安全校验与短链展开
# ---------------------------------------------------------------------------
class UnsafeUrlError(ValueError):
    """URL 不在允许的抖音域名内，或包含内网/IP/非法协议。"""


_SHORT_HOSTS = frozenset({"v.douyin.com", "v.iesdouyin.com"})
_DOUYIN_ROOT_DOMAINS = ("douyin.com", "iesdouyin.com", "amemv.com")
_ALLOWED_PORTS = (None, 80, 443)
_MOBILE_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 11; SAMSUNG SM-G973U) AppleWebKit/537.36 "
    "(KHTML, like Gecko) SamsungBrowser/14.2 Chrome/87.0.4280.141 "
    "Mobile Safari/537.36"
)

# 从分享文案中定位抖音链接：允许省略协议、允许子域名与显式端口。
_URL_RE = re.compile(
    r"(?<![A-Za-z0-9.-])(?:https?://)?(?:[A-Za-z0-9-]+\.)*"
    r"(?:douyin|iesdouyin|amemv)\.com(?::[0-9]{1,5})?/"
    r"[^\s<>\"'，。；、）】》\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]*",
    re.IGNORECASE,
)
# 真实 App 直播分享短链最终落到 webcast.amemv.com/reflow/<room_id>。
_REFLOW_PATH_RE = re.compile(r"/webcast/reflow/([0-9]{5,25})")
# 分享文案/链接末尾常见的标点，需要从 URL 尾部去掉。
_TRAILING_PUNCT = ".,;:!?)]}>\"'，。；：！？、）】》”’"
_RID_SEGMENT_RE = re.compile(r"^[0-9]{1,20}$")
_SEC_UID_RE = re.compile(r"^[A-Za-z0-9_-]{6,128}$")
_UNIQUE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def _host_is_douyin(host: str) -> bool:
    host = (host or "").lower().rstrip(".")
    return any(
        host == domain or host.endswith("." + domain)
        for domain in _DOUYIN_ROOT_DOMAINS
    )


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def validate_douyin_url(url: str) -> str:
    """校验并规范化抖音域名的 http(s) URL；不安全时抛 :class:`UnsafeUrlError`。"""
    text = (url or "").strip()
    if not text:
        raise UnsafeUrlError("链接为空")
    if text.startswith("//"):
        text = "https:" + text
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
    except ValueError as exc:
        raise UnsafeUrlError(f"链接格式无法解析：{exc}") from exc
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise UnsafeUrlError(f"不支持的协议 {scheme or '空'}，仅允许 http/https")
    if parts.username or parts.password:
        raise UnsafeUrlError("链接不能包含用户名或密码")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeUrlError("链接缺少域名")
    if _is_ip_literal(host):
        raise UnsafeUrlError("不允许直接访问 IP 地址")
    if host == "localhost" or host.endswith(".local"):
        raise UnsafeUrlError("不允许访问本地/内网主机")
    if not _host_is_douyin(host):
        raise UnsafeUrlError(f"不支持的域名 {host}，仅允许抖音域名")
    try:
        port = parts.port
    except ValueError as exc:
        raise UnsafeUrlError(f"端口非法：{exc}") from exc
    if port not in _ALLOWED_PORTS:
        raise UnsafeUrlError(f"不支持的端口 {port}")
    return urlunsplit(
        (scheme, parts.netloc, parts.path or "/", parts.query, parts.fragment)
    )


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """逐跳校验重定向目标，限制跳转次数并拒绝非抖音/内网目标。"""

    def __init__(self, max_hops: int = 5) -> None:
        super().__init__()
        self.max_hops = max(1, int(max_hops))
        self.hops: list[str] = []
        self.failure = ""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        target = urljoin(req.full_url, newurl)
        if len(self.hops) >= self.max_hops:
            self.failure = f"重定向次数超过 {self.max_hops} 次，已停止展开"
            raise urllib.error.HTTPError(
                target, code, self.failure, headers, fp
            )
        try:
            safe = validate_douyin_url(target)
        except UnsafeUrlError as exc:
            self.failure = f"重定向目标不安全：{exc}"
            raise urllib.error.HTTPError(
                target, code, self.failure, headers, fp
            ) from exc
        self.hops.append(safe)
        return super().redirect_request(req, fp, code, msg, headers, safe)


def _build_safe_opener(proxy: Optional[ProxySettings], handler: _SafeRedirectHandler):
    settings = proxy or ProxySettings.from_env()
    return urllib.request.build_opener(
        urllib.request.ProxyHandler(dict(settings.proxies)), handler
    )


def expand_short_url(
    url: str,
    *,
    proxy: Optional[ProxySettings] = None,
    timeout_s: float = 8.0,
    max_hops: int = 5,
) -> ExpansionResult:
    """安全展开抖音短链。

    只允许抖音域名；每一跳都校验协议/域名/端口，禁止 IP、内网和认证信息。
    网络失败、跳转失败、超过次数都返回 ``error``，不向 GUI 抛异常。
    """
    try:
        start = validate_douyin_url(url)
    except UnsafeUrlError as exc:
        return ExpansionResult(error_kind="unsafe", error=str(exc))
    handler = _SafeRedirectHandler(max_hops=max_hops)
    opener = _build_safe_opener(proxy, handler)
    request = urllib.request.Request(
        start,
        headers={
            "User-Agent": _MOBILE_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
        },
        method="GET",
    )
    try:
        with opener.open(request, timeout=timeout_s) as response:
            final = response.geturl()
            try:
                response.read(2048)
            except Exception:  # noqa: BLE001 - 只读取少量内容即可拿到最终地址
                pass
            status = getattr(response, "status", 200)
    except urllib.error.HTTPError as exc:
        final = exc.url or start
        if handler.failure:
            return ExpansionResult(
                hops=tuple(handler.hops),
                error_kind="blocked",
                error=handler.failure,
            )
        if 300 <= exc.code < 400:
            return ExpansionResult(
                hops=tuple(handler.hops),
                error_kind="redirect",
                error=f"重定向未完成（HTTP {exc.code}）",
            )
        # 4xx/5xx 说明短链已经跳到目标页，只是页面拒绝匿名访问；
        # 仍把最终地址交给上层判断类型，但记录 HTTP 状态。
        try:
            final_safe = validate_douyin_url(final)
        except UnsafeUrlError as unsafe:
            return ExpansionResult(
                hops=tuple(handler.hops),
                error_kind="unsafe",
                error=str(unsafe),
            )
        return ExpansionResult(
            url=final_safe,
            hops=tuple(handler.hops),
            status=exc.code,
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return ExpansionResult(
            hops=tuple(handler.hops),
            error_kind="network",
            error=f"短链展开请求失败：{reason}",
        )
    except ValueError as exc:
        return ExpansionResult(error_kind="invalid", error=f"短链展开失败：{exc}")

    try:
        final_safe = validate_douyin_url(final)
    except UnsafeUrlError as exc:
        return ExpansionResult(
            hops=tuple(handler.hops), error_kind="unsafe", error=str(exc)
        )
    return ExpansionResult(
        url=final_safe, hops=tuple(handler.hops), status=status
    )


def fetch_douyin_page(
    url: str,
    *,
    proxy: Optional[ProxySettings] = None,
    timeout_s: float = 10.0,
    cookie: Optional[str] = None,
    max_bytes: int = 2_000_000,
) -> tuple[int, str]:
    """安全抓取抖音站内页面，返回 ``(HTTP 状态码, 文本)``。

    只用于推荐页/搜索页的候选提取；任何非抖音跳转都会被拒绝。
    """
    start = validate_douyin_url(url)
    # 搜索关键词可能包含中文；http.client 只接受 ASCII 请求行，这里做百分号编码。
    parts = urlsplit(start)
    start = urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            quote(parts.path, safe="/%:@!$&'()*+,;=-._~"),
            quote(parts.query, safe="=&%:@!$'()*+,;/?-._~"),
            "",
        )
    )
    handler = _SafeRedirectHandler(max_hops=5)
    opener = _build_safe_opener(proxy, handler)
    headers = {
        "User-Agent": _MOBILE_USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if cookie:
        headers["Cookie"] = cookie
    request = urllib.request.Request(start, headers=headers, method="GET")
    try:
        with opener.open(request, timeout=timeout_s) as response:
            body = response.read(max_bytes)
            return getattr(response, "status", 200), body.decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if handler.failure:
            raise UnsafeUrlError(handler.failure) from exc
        try:
            body = exc.read(max_bytes) if hasattr(exc, "read") else b""
        except Exception:  # noqa: BLE001
            body = b""
        return exc.code, body.decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise OSError(f"页面请求失败：{reason}") from exc


# ---------------------------------------------------------------------------
# 输入预处理与类型识别
# ---------------------------------------------------------------------------
_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff"), None)


def preprocess_input(value: str) -> PreprocessedInput:
    """清理输入并提取其中的抖音链接。"""
    raw = value or ""
    cleaned = raw.translate(_ZERO_WIDTH).replace("\u3000", " ").strip()
    urls: list[str] = []
    for match in _URL_RE.finditer(cleaned):
        url = match.group(0).strip().rstrip(_TRAILING_PUNCT)
        if not url:
            continue
        normalized = url if "://" in url else "https://" + url
        if normalized not in urls:
            urls.append(normalized)
    return PreprocessedInput(raw=raw, cleaned=cleaned, urls=tuple(urls))


def classify_url(url: str) -> UrlInfo:
    """识别单个链接的入口类型（不做网络请求）。"""
    try:
        parts = urlsplit(url if "://" in url else "https://" + url)
    except ValueError:
        return UrlInfo(kind=EntryKind.UNKNOWN, host="")
    host = (parts.hostname or "").lower().rstrip(".")
    segments = [unquote(segment).lower() for segment in parts.path.split("/") if segment]
    query = parse_qs(parts.query)
    if host in _SHORT_HOSTS:
        return UrlInfo(kind=EntryKind.LIVE_SHORT_LINK, host=host, is_short=True)
    if not _host_is_douyin(host):
        return UrlInfo(kind=EntryKind.UNKNOWN, host=host)
    if host == "webcast.amemv.com":
        reflow = _REFLOW_PATH_RE.search(parts.path)
        if reflow:
            sec_uid = ""
            for key in ("sec_user_id", "sec_uid"):
                values = query.get(key) or []
                if values:
                    sec_uid = values[0]
                    break
            return UrlInfo(
                kind=EntryKind.LIVE_REFLOW_PAGE,
                host=host,
                sec_uid=sec_uid,
                room_id=reflow.group(1),
            )
        return UrlInfo(kind=EntryKind.UNKNOWN, host=host)
    if host == "live.douyin.com":
        if segments and _RID_SEGMENT_RE.fullmatch(segments[0]):
            return UrlInfo(kind=EntryKind.LIVE_PAGE, host=host, web_rid=segments[0])
        rid = _rid_from_any(parts)
        if rid:
            return UrlInfo(kind=EntryKind.LIVE_PAGE, host=host, web_rid=rid)
        return UrlInfo(kind=EntryKind.LIVE_RECOMMEND_PAGE, host=host)
    sec_uid = extract_user_sec_uid(url)
    if sec_uid:
        return UrlInfo(kind=EntryKind.USER_PROFILE_URL, host=host, sec_uid=sec_uid)
    rid = _rid_from_any(parts)
    if rid:
        if "follow" in segments:
            return UrlInfo(kind=EntryKind.LIVE_PAGE_FOLLOW, host=host, web_rid=rid)
        if "live" in segments:
            return UrlInfo(kind=EntryKind.LIVE_PAGE_WWW, host=host, web_rid=rid)
        return UrlInfo(kind=EntryKind.LIVE_PAGE, host=host, web_rid=rid)
    if "search" in segments:
        keyword = segments[segments.index("search") + 1] if segments.index("search") + 1 < len(segments) else ""
        return UrlInfo(kind=EntryKind.LIVE_SEARCH_PAGE, host=host, keyword=keyword)
    if "recommend" in segments or "recommend" in query:
        return UrlInfo(kind=EntryKind.LIVE_RECOMMEND_PAGE, host=host)
    if not segments:
        return UrlInfo(kind=EntryKind.LIVE_RECOMMEND_PAGE, host=host)
    return UrlInfo(kind=EntryKind.UNKNOWN, host=host)


def _rid_from_any(parts) -> str:  # noqa: ANN001 - urlsplit 结果
    """按路径整段数字或 live_web_rid 参数提取房间号。"""
    segments = [unquote(segment) for segment in parts.path.split("/") if segment]
    if (parts.hostname or "").lower() == "live.douyin.com":
        if segments and _RID_SEGMENT_RE.fullmatch(segments[0]):
            return segments[0]
    for index in range(len(segments) - 1):
        if segments[index].lower() == "live" and _RID_SEGMENT_RE.fullmatch(
            segments[index + 1]
        ):
            return segments[index + 1]
    for value in parse_qs(parts.query).get("live_web_rid", []):
        if _RID_SEGMENT_RE.fullmatch(value) or _UNIQUE_ID_RE.fullmatch(value):
            return value
    return ""


def classify_text(text: str) -> tuple[EntryKind, str]:
    """识别不含链接的文本入口，返回 ``(类型, 规范化标识)``。

    显式前缀可消除歧义：``uid:`` / ``sec_uid:`` / ``id:`` / ``rid:``。
    """
    value = (text or "").strip()
    lowered = value.lower()
    for prefix, kind in (
        ("uid:", EntryKind.UID),
        ("uid：", EntryKind.UID),
        ("sec_uid:", EntryKind.SEC_UID),
        ("sec_uid：", EntryKind.SEC_UID),
        ("search:", EntryKind.LIVE_SEARCH_PAGE),
        ("id:", EntryKind.ROOM_ID),
        ("rid:", EntryKind.ROOM_ID),
        ("room:", EntryKind.ROOM_ID),
        ("dy:", EntryKind.DOUYIN_ID),
        ("douyin:", EntryKind.DOUYIN_ID),
    ):
        if lowered.startswith(prefix):
            return kind, value[len(prefix):].strip()
    if value.startswith("MS4wLjAB") and _SEC_UID_RE.fullmatch(value):
        return EntryKind.SEC_UID, value
    if _RID_SEGMENT_RE.fullmatch(value):
        # 纯数字既可能是直播间 ID 也可能是 UID：默认按直播间处理，
        # 但必须经过真实接口确认后才允许添加（见 EntryResolver）。
        return EntryKind.ROOM_ID, value
    if _UNIQUE_ID_RE.fullmatch(value):
        return EntryKind.DOUYIN_ID, value
    return EntryKind.UNKNOWN, value


# ---------------------------------------------------------------------------
# 统一解析器
# ---------------------------------------------------------------------------
ExpandFn = Callable[[str], ExpansionResult]
ProfileFn = Callable[[str], object]
ProbeFn = Callable[[str], RoomProbe]
LookupFn = Callable[[str, str], object]
FetchPageFn = Callable[[str], tuple[int, str]]

_WEB_RID_IN_PAGE_RE = re.compile(r'"web_rid"\s*:\s*"?([0-9]{5,20})"?')


def extract_room_candidates_from_page(text: str, limit: int = 20) -> list[str]:
    """从页面内嵌数据中提取可靠的 web_rid 列表（去重、保序）。

    只接受带引号的 ``web_rid`` 字段，绝不根据页面上的普通数字猜测房间号。
    """
    seen: list[str] = []
    for match in _WEB_RID_IN_PAGE_RE.finditer(text or ""):
        rid = match.group(1)
        if rid not in seen:
            seen.append(rid)
            if len(seen) >= limit:
                break
    return seen


class EntryResolver:
    """把任意抖音入口解析为统一候选。

    所有网络能力通过构造参数注入，未注入时返回明确的能力边界提示。
    """

    def __init__(
        self,
        *,
        expand: Optional[ExpandFn] = None,
        resolve_profile: Optional[ProfileFn] = None,
        probe_room: Optional[ProbeFn] = None,
        lookup_identifier: Optional[LookupFn] = None,
        fetch_page: Optional[FetchPageFn] = None,
    ) -> None:
        self._expand = expand
        self._resolve_profile = resolve_profile
        self._probe_room = probe_room
        self._lookup_identifier = lookup_identifier
        self._fetch_page = fetch_page

    # -- 公共入口 ---------------------------------------------------------
    def resolve(self, value: str) -> EntryResult:
        """识别任意输入，返回统一结果；不会向调用方抛异常。"""
        pre = preprocess_input(value)
        if not pre.cleaned:
            return EntryResult(
                kind=EntryKind.UNKNOWN,
                status=STATUS_ERROR,
                raw_input=pre.raw,
                errors=("输入为空",),
                suggestion="请粘贴抖音分享内容、链接，或输入抖音号 / UID / sec_uid / 房间号",
            )
        try:
            if pre.urls:
                return self._resolve_urls(pre)
            return self._resolve_text(pre)
        except Exception as exc:  # noqa: BLE001 - 识别层不得让 GUI 崩溃
            logger.exception("统一入口识别异常 input=%r", pre.cleaned[:200])
            return EntryResult(
                kind=EntryKind.UNKNOWN,
                status=STATUS_ERROR,
                raw_input=pre.raw,
                urls=pre.urls,
                errors=(f"识别过程异常：{exc}",),
                suggestion="请重试；若持续失败，请粘贴完整的主页或直播间地址",
            )

    # -- 链接入口 ---------------------------------------------------------
    def _resolve_urls(self, pre: PreprocessedInput) -> EntryResult:
        targets: list[tuple[UrlInfo, str, EntryKind]] = []
        expansion_errors: list[str] = []
        for url in pre.urls:
            info = classify_url(url)
            source_url = url
            entry_kind = info.kind
            if info.kind == EntryKind.LIVE_SHORT_LINK:
                expanded = self._expand_short(url)
                if not expanded.ok:
                    expansion_errors.append(expanded.error)
                    continue
                source_url = expanded.url
                info = classify_url(source_url)
                if info.kind in (EntryKind.LIVE_SHORT_LINK, EntryKind.UNKNOWN):
                    expansion_errors.append(
                        f"短链已展开为 {source_url}，但无法识别目标类型"
                    )
                    continue
                entry_kind = (
                    EntryKind.USER_PROFILE_SHORT_LINK
                    if info.kind == EntryKind.USER_PROFILE_URL
                    else EntryKind.LIVE_SHORT_LINK
                )
            if info.kind == EntryKind.UNKNOWN:
                expansion_errors.append(
                    f"链接不是可识别的抖音直播间/主播主页：{source_url}"
                )
                continue
            if pre.is_share_text and info.kind in (
                EntryKind.LIVE_PAGE,
                EntryKind.LIVE_PAGE_WWW,
                EntryKind.LIVE_PAGE_FOLLOW,
                EntryKind.LIVE_REFLOW_PAGE,
                EntryKind.LIVE_SHORT_LINK,
            ):
                marker = pre.cleaned
                entry_kind = (
                    EntryKind.LIVE_SHARE_TEXT
                    if any(
                        token in marker
                        for token in ("复制打开抖音", "看看", "直播间", "长按复制")
                    )
                    else EntryKind.LIVE_SHARE_CARD
                )
            key = (info.kind, info.web_rid, info.sec_uid, source_url)
            if not any(
                (item.kind, item.web_rid, item.sec_uid, item_source) == key
                for item, item_source, _ in targets
            ):
                targets.append((info, source_url, entry_kind))

        if not targets:
            message = expansion_errors[0] if expansion_errors else "未找到可识别的抖音链接"
            return EntryResult(
                kind=EntryKind.LIVE_SHORT_LINK
                if any("v.douyin.com" in url for url in pre.urls)
                else EntryKind.UNKNOWN,
                status=STATUS_ERROR,
                raw_input=pre.raw,
                urls=pre.urls,
                errors=tuple(expansion_errors) or (message,),
                suggestion="请在浏览器中打开该链接，复制展开后的完整地址再识别",
            )

        results: list[EntryResult] = []
        entry_kind = targets[0][2]
        for info, source_url, target_kind in targets:
            results.append(self._resolve_target(info, source_url, target_kind))

        candidates: list[EntryCandidate] = []
        candidate_errors: list[str] = list(expansion_errors)
        for result in results:
            candidates.extend(result.candidates)
            candidate_errors.extend(result.errors)

        # 单目标：直接沿用该目标的真实状态（LIMITED/ERROR 不得被改写成 OK）。
        if len(targets) == 1:
            single_result = results[0]
            single_result.kind = entry_kind
            single_result.raw_input = pre.raw
            single_result.urls = pre.urls
            if candidate_errors:
                single_result.errors = tuple(dict.fromkeys(candidate_errors))
            if (
                single_result.status == STATUS_OK
                and single_result.primary is not None
                and not single_result.primary.verified
            ):
                single_result.status = STATUS_UNVERIFIED
            return single_result

        if not candidates:
            limited = any(result.status == STATUS_LIMITED for result in results)
            suggestion = next(
                (result.suggestion for result in results if result.suggestion), ""
            )
            return EntryResult(
                kind=entry_kind,
                status=STATUS_LIMITED if limited else STATUS_ERROR,
                raw_input=pre.raw,
                urls=pre.urls,
                errors=tuple(candidate_errors) or ("未能解析出可添加的主播或直播间",),
                suggestion=suggestion
                or "请确认链接是否有效，或改用主播主页地址重试",
            )
        return EntryResult(
            kind=entry_kind,
            status=STATUS_NEED_SELECTION,
            candidates=candidates,
            raw_input=pre.raw,
            urls=pre.urls,
            errors=tuple(candidate_errors),
            suggestion="检测到多个目标，请选择要添加的主播或直播间",
        )

    def _resolve_text(self, pre: PreprocessedInput) -> EntryResult:
        kind, identifier = classify_text(pre.cleaned)
        if kind == EntryKind.UNKNOWN:
            has_link = "://" in pre.cleaned or "douyin.com" in pre.cleaned.lower()
            errors = (
                ("这不是可识别的抖音链接：仅支持 douyin.com / iesdouyin.com 域名",)
                if has_link
                else ("无法识别输入类型",)
            )
            return EntryResult(
                kind=kind,
                status=STATUS_ERROR,
                raw_input=pre.raw,
                errors=errors,
                suggestion=(
                    "支持：App 分享内容、直播间/主页链接、抖音号、UID、sec_uid、"
                    "纯数字房间号；UID/sec_uid 建议使用 uid: / sec_uid: 前缀"
                ),
            )
        if kind == EntryKind.ROOM_ID:
            # 纯数字既可能是房间号，也可能是数字型抖音号。优先尝试抖音号反查，
            # 能取到真实 sec_uid 时按抖音号处理；否则回退到房间存在性探测。
            profile = self._try_numeric_lookup(identifier)
            if profile is not None:
                return self._identifier_result(
                    identifier, EntryKind.DOUYIN_ID, pre.cleaned, profile=profile
                )
        return self._resolve_target(
            UrlInfo(kind=kind, host=""),
            "",
            kind,
            identifier=identifier,
            raw=pre.cleaned,
        )

    def _try_numeric_lookup(self, identifier: str):
        """纯数字输入先尝试按抖音号反查；失败返回 ``None`` 交由房间探测。"""
        if self._lookup_identifier is None:
            return None
        try:
            return self._lookup_identifier(identifier, "unique_id")
        except Exception:  # noqa: BLE001 - 反查失败不影响房间号识别
            return None

    # -- 单个目标 ---------------------------------------------------------
    def _resolve_target(
        self,
        info: UrlInfo,
        source_url: str,
        entry_kind: EntryKind,
        *,
        identifier: str = "",
        raw: str = "",
    ) -> EntryResult:
        if info.kind in (
            EntryKind.LIVE_PAGE,
            EntryKind.LIVE_PAGE_WWW,
            EntryKind.LIVE_PAGE_FOLLOW,
        ):
            return self._live_result(info.web_rid, entry_kind, source_url, raw)
        if info.kind == EntryKind.USER_PROFILE_URL:
            return self._profile_result(info.sec_uid, entry_kind, source_url, raw)
        if info.kind == EntryKind.LIVE_REFLOW_PAGE:
            return self._reflow_result(info, entry_kind, source_url, raw)
        if info.kind in (EntryKind.LIVE_RECOMMEND_PAGE, EntryKind.LIVE_SEARCH_PAGE):
            return self._page_result(info, entry_kind, source_url, raw)
        if info.kind == EntryKind.ROOM_ID:
            return self._live_result(identifier, entry_kind, "", raw)
        if info.kind in (EntryKind.DOUYIN_ID, EntryKind.UID):
            return self._identifier_result(identifier, entry_kind, raw)
        if info.kind == EntryKind.SEC_UID:
            return self._profile_result(identifier, entry_kind, "", raw)
        return EntryResult(
            kind=entry_kind,
            status=STATUS_ERROR,
            raw_input=raw,
            errors=("不支持的入口类型",),
        )

    def _reflow_result(
        self,
        info: UrlInfo,
        entry_kind: EntryKind,
        source_url: str,
        raw: str,
    ) -> EntryResult:
        """处理 App 分享短链的真实落地页（webcast.amemv.com/reflow）。

        落地页本身没有 web_rid，但带有主播 ``sec_user_id``；用现有主页解析
        取得可监控抖音号，并把落地页的 room_id 一并展示。
        """
        if not info.sec_uid:
            return EntryResult(
                kind=entry_kind,
                status=STATUS_LIMITED,
                raw_input=raw,
                urls=(source_url,) if source_url else (),
                errors=("分享落地页未包含可识别的主播 sec_uid",),
                suggestion="请在抖音 App 中重新分享该直播间，或粘贴主播主页链接",
            )
        result = self._profile_result(info.sec_uid, entry_kind, "", raw)
        candidate = result.primary
        if candidate is not None:
            if info.room_id and not candidate.room_id:
                candidate.room_id = info.room_id
            candidate.source_url = source_url
            if info.room_id:
                candidate.warnings = candidate.warnings + (
                    f"分享落地页 room_id：{info.room_id}",
                )
        result.urls = (source_url,) if source_url else result.urls
        return result

    def _expand_short(self, url: str) -> ExpansionResult:
        if self._expand is None:
            return ExpansionResult(
                error_kind="unsupported", error="当前版本不支持短链展开"
            )
        try:
            return self._expand(url)
        except Exception as exc:  # noqa: BLE001 - 展开失败转为可读原因
            logger.warning("短链展开异常 url=%s", url, exc_info=True)
            return ExpansionResult(error_kind="error", error=f"短链展开失败：{exc}")

    def _probe(self, web_rid: str) -> RoomProbe:
        if self._probe_room is None:
            return RoomProbe(error_kind="unsupported", error="当前解析器不支持房间探测")
        try:
            return self._probe_room(web_rid)
        except NotImplementedError:
            return RoomProbe(error_kind="unsupported", error="当前解析器不支持房间探测")
        except Exception as exc:  # noqa: BLE001
            logger.warning("房间探测异常 web_rid=%s", web_rid, exc_info=True)
            return RoomProbe(error_kind="error", error=str(exc))

    def _live_result(
        self,
        web_rid: str,
        entry_kind: EntryKind,
        source_url: str,
        raw: str,
    ) -> EntryResult:
        rid = (web_rid or "").strip()
        if not rid:
            return EntryResult(
                kind=entry_kind,
                status=STATUS_ERROR,
                raw_input=raw,
                errors=("链接中没有有效的直播间号",),
                suggestion="请使用 live.douyin.com/<数字> 形式的地址",
            )
        probe = self._probe(rid)
        warnings: tuple[str, ...] = ()
        if probe.exists:
            candidate = EntryCandidate(
                kind=entry_kind,
                web_rid=rid,
                room_id=probe.room_id,
                nickname=probe.anchor_name,
                title=probe.title,
                live_status=probe.status,
                source_url=source_url,
                verified=True,
            )
            return EntryResult(
                kind=entry_kind,
                status=STATUS_OK,
                candidates=[candidate],
                raw_input=raw,
                urls=(source_url,) if source_url else (),
            )
        if probe.error:
            warnings = (f"未能在线确认直播状态：{probe.error}",)
        candidate = EntryCandidate(
            kind=entry_kind,
            web_rid=rid,
            source_url=source_url,
            verified=False,
            warnings=warnings,
        )
        return EntryResult(
            kind=entry_kind,
            status=STATUS_UNVERIFIED,
            candidates=[candidate],
            raw_input=raw,
            urls=(source_url,) if source_url else (),
            errors=warnings,
            suggestion="可以添加并监控；未开播或暂时无法访问不代表链接无效",
        )

    def _profile_result(
        self,
        sec_uid: str,
        entry_kind: EntryKind,
        source_url: str,
        raw: str,
    ) -> EntryResult:
        sec_uid = (sec_uid or "").strip()
        if not sec_uid:
            return EntryResult(
                kind=entry_kind,
                status=STATUS_ERROR,
                raw_input=raw,
                errors=("没有识别到有效的 sec_uid",),
                suggestion="请粘贴 www.douyin.com/user/<sec_uid> 形式的主页地址",
            )
        if self._resolve_profile is None:
            return EntryResult(
                kind=entry_kind,
                status=STATUS_LIMITED,
                raw_input=raw,
                errors=("当前解析器不支持主播主页解析",),
                suggestion="请稍后重试或更新到支持主页解析的版本",
            )
        target = source_url or f"https://www.douyin.com/user/{sec_uid}"
        try:
            profile = self._resolve_profile(target)
        except NotImplementedError:
            return EntryResult(
                kind=entry_kind,
                status=STATUS_LIMITED,
                raw_input=raw,
                errors=("当前解析器不支持主播主页解析",),
            )
        except ValueError as exc:
            return EntryResult(
                kind=entry_kind,
                status=STATUS_ERROR,
                raw_input=raw,
                errors=(str(exc),),
                suggestion="主播未开播不代表主页无效；可稍后重试或配置 Cookie 增强",
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("主播主页解析失败 sec_uid=%s", sec_uid)
            return EntryResult(
                kind=entry_kind,
                status=STATUS_ERROR,
                raw_input=raw,
                errors=(f"主播主页解析失败：{exc}",),
                suggestion="请检查网络或代理设置后重试",
            )

        web_rid = getattr(profile, "web_rid", "") or ""
        nickname = getattr(profile, "nickname", "") or ""
        unique_id = getattr(profile, "unique_id", "") or ""
        short_id = getattr(profile, "short_id", "") or ""
        resolution_sec = getattr(profile, "sec_uid", "") or sec_uid
        live_status = getattr(profile, "live_status", None)
        errors = tuple(getattr(profile, "errors", ()) or ())
        missing = tuple(getattr(profile, "missing_fields", ()) or ())
        warnings = tuple(f"未取得：{name}" for name in missing)
        if not web_rid:
            candidate = EntryCandidate(
                kind=entry_kind,
                sec_uid=resolution_sec,
                unique_id=unique_id,
                short_id=short_id,
                nickname=nickname,
                live_status=live_status,
                source_url=source_url,
                verified=False,
                warnings=warnings,
            )
            return EntryResult(
                kind=entry_kind,
                status=STATUS_LIMITED,
                candidates=[candidate],
                raw_input=raw,
                urls=(source_url,) if source_url else (),
                errors=errors or ("已识别主播主页，但未取得可监控的抖音号",),
                suggestion=(
                    "主播未开播不代表主页无效；可稍后重试，"
                    "或在设置中配置 Cookie 作为可选增强"
                ),
            )
        candidate = EntryCandidate(
            kind=entry_kind,
            web_rid=web_rid,
            sec_uid=resolution_sec,
            unique_id=unique_id,
            short_id=short_id,
            nickname=nickname,
            live_status=live_status,
            source_url=source_url,
            verified=True,
            warnings=warnings,
        )
        return EntryResult(
            kind=entry_kind,
            status=STATUS_OK,
            candidates=[candidate],
            raw_input=raw,
            urls=(source_url,) if source_url else (),
            errors=errors,
        )

    def _identifier_result(
        self, identifier: str, entry_kind: EntryKind, raw: str, *, profile=None
    ) -> EntryResult:
        text = (identifier or "").strip()
        if not text:
            return EntryResult(
                kind=entry_kind,
                status=STATUS_ERROR,
                raw_input=raw,
                errors=("抖音号 / UID 不能为空",),
            )
        if profile is None:
            if self._lookup_identifier is None:
                return EntryResult(
                    kind=entry_kind,
                    status=STATUS_LIMITED,
                    raw_input=raw,
                    errors=("当前版本不支持按抖音号/UID 反查主播",),
                    suggestion="请粘贴主播主页链接或 sec_uid",
                )
            kind_name = "unique_id" if entry_kind == EntryKind.DOUYIN_ID else "uid"
            try:
                profile = self._lookup_identifier(text, kind_name)
            except NotImplementedError:
                return EntryResult(
                    kind=entry_kind,
                    status=STATUS_LIMITED,
                    raw_input=raw,
                    errors=("当前解析器不支持标识反查",),
                    suggestion="请粘贴主播主页链接或 sec_uid",
                )
            except ValueError as exc:
                return EntryResult(
                    kind=entry_kind,
                    status=STATUS_LIMITED,
                    raw_input=raw,
                    errors=(str(exc),),
                    suggestion="抖音号/UID 反查依赖平台接口；可改用主播主页链接",
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception("标识反查失败 identifier=%r", text)
                return EntryResult(
                    kind=entry_kind,
                    status=STATUS_ERROR,
                    raw_input=raw,
                    errors=(f"标识反查失败：{exc}",),
                    suggestion="请检查网络或改用主播主页链接",
                )
        # 复用主页结果标准化，但保留原始入口类型。
        sec_uid = getattr(profile, "sec_uid", "") or ""
        web_rid = getattr(profile, "web_rid", "") or ""
        candidate = EntryCandidate(
            kind=entry_kind,
            web_rid=web_rid,
            sec_uid=sec_uid,
            unique_id=getattr(profile, "unique_id", "") or text,
            short_id=getattr(profile, "short_id", "") or "",
            nickname=getattr(profile, "nickname", "") or "",
            live_status=getattr(profile, "live_status", None),
            verified=bool(web_rid),
            warnings=tuple(
                f"未取得：{name}"
                for name in (getattr(profile, "missing_fields", ()) or ())
            ),
        )
        if not web_rid:
            return EntryResult(
                kind=entry_kind,
                status=STATUS_LIMITED,
                candidates=[candidate],
                raw_input=raw,
                errors=("反查到了主播身份，但未取得可监控的抖音号",),
                suggestion="可稍后重试，或直接粘贴主播主页链接",
            )
        return EntryResult(
            kind=entry_kind,
            status=STATUS_OK,
            candidates=[candidate],
            raw_input=raw,
            errors=tuple(getattr(profile, "errors", ()) or ()),
        )

    def _page_result(
        self,
        info: UrlInfo,
        entry_kind: EntryKind,
        source_url: str,
        raw: str,
    ) -> EntryResult:
        if self._fetch_page is None:
            return EntryResult(
                kind=entry_kind,
                status=STATUS_LIMITED,
                raw_input=raw,
                urls=(source_url,) if source_url else (),
                errors=("当前版本不支持推荐页/搜索页解析",),
                suggestion="请打开具体直播间或主播主页后复制链接",
            )
        try:
            status, text = self._fetch_page(source_url)
        except UnsafeUrlError as exc:
            return EntryResult(
                kind=entry_kind,
                status=STATUS_ERROR,
                raw_input=raw,
                errors=(str(exc),),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("推荐页/搜索页请求失败 url=%s", source_url, exc_info=True)
            return EntryResult(
                kind=entry_kind,
                status=STATUS_LIMITED,
                raw_input=raw,
                urls=(source_url,) if source_url else (),
                errors=(f"页面请求失败：{exc}",),
                suggestion="请检查网络或代理设置后重试",
            )
        if status != 200:
            return EntryResult(
                kind=entry_kind,
                status=STATUS_LIMITED,
                raw_input=raw,
                urls=(source_url,),
                errors=(f"页面返回 HTTP {status}",),
                suggestion="该页面可能需要登录；请打开具体直播间后复制链接",
            )
        rids = extract_room_candidates_from_page(text)
        if not rids:
            reason = (
                "页面需要登录或依赖动态加载，未能获取可可靠识别的直播间列表；"
                "不会凭空生成直播间 ID"
            )
            return EntryResult(
                kind=entry_kind,
                status=STATUS_LIMITED,
                raw_input=raw,
                urls=(source_url,),
                errors=(reason,),
                suggestion="请在抖音 App/网页中打开具体直播间或主播主页后复制链接",
            )
        candidates = [
            EntryCandidate(
                kind=entry_kind,
                web_rid=rid,
                source_url=source_url,
                verified=False,
            )
            for rid in rids
        ]
        return EntryResult(
            kind=entry_kind,
            status=STATUS_NEED_SELECTION,
            candidates=candidates,
            raw_input=raw,
            urls=(source_url,),
            suggestion="页面中找到多个直播间，请选择要添加的目标",
        )


__all__ = [
    "ENTRY_KIND_LABELS",
    "EntryCandidate",
    "EntryKind",
    "EntryResolver",
    "EntryResult",
    "ExpansionResult",
    "PreprocessedInput",
    "STATUS_ERROR",
    "STATUS_LIMITED",
    "STATUS_NEED_SELECTION",
    "STATUS_OK",
    "STATUS_UNVERIFIED",
    "UnsafeUrlError",
    "UrlInfo",
    "classify_text",
    "classify_url",
    "expand_short_url",
    "extract_room_candidates_from_page",
    "fetch_douyin_page",
    "kind_label",
    "preprocess_input",
    "validate_douyin_url",
]
