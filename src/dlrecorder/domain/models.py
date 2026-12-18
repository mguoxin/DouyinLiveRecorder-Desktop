"""直播间领域实体（不依赖 Qt）。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import parse_qs, urlsplit

from .states import RoomState

_WEB_RID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_MAX_DISPLAY_NAME_LEN = 64

# 支持的抖音域名：直播间页（live.douyin.com）与站内页面（www.douyin.com / douyin.com）。
_LIVE_HOSTS = frozenset({"live.douyin.com", "www.douyin.com", "douyin.com"})
# 路径中的房间号只按“整段数字”识别，避免从 anchor_id 等参数或其他位置误取数字。
# 路径中的房间号只按“整段 ASCII 数字”识别，避免从 anchor_id 等参数或其他位置误取数字；
# 这里不用 \d，因为 \d 会匹配全角/其他语言的 Unicode 十进制数字。
_RID_SEGMENT_RE = re.compile(r"^[0-9]{1,20}$")
# 从文本中定位抖音链接（可带分享文案，scheme 可省略，允许显式端口）。
_DOUYIN_URL_RE = re.compile(
    r"(?<![A-Za-z0-9.-])(?:https?://)?(?:(?:live|www)\.)?douyin\.com(?::[0-9]{1,5})?/"
    r"[^\s'\"<>，。；、）()]*",
    re.IGNORECASE,
)
# 直播首页形式的链接把房间号放在查询参数里：
# live.douyin.com/?...&live_web_rid=<rid>&...（仅抖音域名下生效）。
_LIVE_RID_PARAM_RE = re.compile(
    r"[?&]live_web_rid=(?P<rid>[A-Za-z0-9_.-]{1,64})", re.IGNORECASE
)
# 手机端分享的短链接（v.douyin.com/xxxx）需要联网跳转才能得到 web_rid。
_SHORT_LINK_RE = re.compile(
    r"(?:https?://)?(?:v\.douyin\.com|v\.iesdouyin\.com)/\S+", re.IGNORECASE
)
_HOST_RE = re.compile(r"https?://([^/\s?#:]+)", re.IGNORECASE)
# 抖音用户主页链接：www.douyin.com/user/<sec_uid>、
# www.iesdouyin.com/share/user/<sec_uid>。查询参数（如 is_search=1/0）不参与识别。
_USER_PROFILE_RE = re.compile(
    r"(?<![A-Za-z0-9.-])(?:https?://)?(?:www\.|m\.)?(?:douyin|iesdouyin)\.com/"
    r"(?:share/)?user/(?P<sec_uid>[A-Za-z0-9_-]{6,128})",
    re.IGNORECASE,
)
_SEC_UID_QUERY_KEYS = ("sec_user_id", "sec_uid")
_SEC_UID_RE = re.compile(r"^[A-Za-z0-9_-]{6,128}$")

_RID_HINT = (
    "请使用 live.douyin.com/<数字> 或 www.douyin.com/follow/live/<数字> 形式的地址"
)
# 用户主页不是直播间：明确提示，避免把 sec_uid 误当房间号。
_USER_PROFILE_ERROR = (
    "这是抖音用户主页链接：sec_uid 不是直播间 ID。"
    "请直接添加该链接，程序会自动解析抖音号并监控开播；"
    "也可以使用 live.douyin.com/<数字> 形式的直播间地址"
)


def _rid_from_douyin_url(url: str) -> Optional[str]:
    """按抖音链接的结构提取 web_rid；取不到返回 None。

    - ``live.douyin.com/<数字>``：路径首段即房间号；
    - ``www.douyin.com``：路径中 ``live`` 段之后的整段数字
      （``/live/<数字>``、``/root/live/<数字>``、``/follow/live/<数字>`` 等）；
    - 兜底：``live_web_rid`` 查询参数（仅抖音域名）。

    房间号只认“整段数字”，``anchor_id`` 等其他参数不参与识别。
    """
    candidate = url if "://" in url else "https://" + url
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host not in _LIVE_HOSTS:
        return None
    segments = [segment for segment in parts.path.split("/") if segment]
    if host == "live.douyin.com":
        if segments and _RID_SEGMENT_RE.fullmatch(segments[0]):
            return segments[0]
    else:
        for index in range(len(segments) - 1):
            if segments[index].lower() != "live":
                continue
            if _RID_SEGMENT_RE.fullmatch(segments[index + 1]):
                return segments[index + 1]
    for value in parse_qs(parts.query).get("live_web_rid", []):
        if _WEB_RID_RE.fullmatch(value):
            return value
    return None


def extract_live_web_rid(value: str) -> Optional[str]:
    """从文本中提取直播间 web_rid；取不到返回 ``None``（不抛异常）。

    与 :func:`validate_web_rid` 共用同一套链接结构识别规则，供统一入口解析
    先判断“这是不是直播间”再决定是否联网探测，避免把用户主页当成直播间。
    """
    text = (value or "").strip()
    if not text:
        return None
    for match in _DOUYIN_URL_RE.finditer(text):
        rid = _rid_from_douyin_url(match.group(0))
        if rid:
            return rid
    param = _LIVE_RID_PARAM_RE.search(text)
    if param and "douyin.com" in text.lower():
        return param.group("rid")
    return None


def _sec_uid_from_url(url: str) -> Optional[str]:
    """从 reflow 等链接的查询参数中提取 sec_user_id / sec_uid。"""
    candidate = url if "://" in url else "https://" + url
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host != "douyin.com" and not host.endswith(".douyin.com"):
        return None
    query = parse_qs(parts.query)
    for key in _SEC_UID_QUERY_KEYS:
        for value in query.get(key, []):
            if _SEC_UID_RE.fullmatch(value):
                return value
    return None


def extract_user_sec_uid(value: str) -> Optional[str]:
    """从用户主页链接或分享文案提取 sec_uid；取不到返回 None。

    路径中的 ``/user/<sec_uid>`` 优先；``is_search`` 等查询参数完全不参与识别，
    因此同一主页的 ``?is_search=1`` 与 ``?is_search=0`` 结果一致。
    """
    text = (value or "").strip()
    if not text:
        return None
    match = _USER_PROFILE_RE.search(text)
    if match:
        return match.group("sec_uid")
    # 兼容用户直接粘贴 sec_uid 的情况。
    if _SEC_UID_RE.fullmatch(text) and text.startswith("MS4wLjAB"):
        return text
    # 兼容 reflow 等通过查询参数带回 sec_user_id 的链接。
    for match in _DOUYIN_URL_RE.finditer(text):
        sec_uid = _sec_uid_from_url(match.group(0))
        if sec_uid:
            return sec_uid
    return _sec_uid_from_url(text)


def is_user_profile_input(value: str) -> bool:
    """判断输入是否为抖音用户主页链接（或主页 sec_uid）。"""
    return extract_user_sec_uid(value) is not None


def _extract_web_rid(text: str) -> str:
    """从输入中提取 web_rid；纯 ID 原样返回，无法识别时抛 ValueError。"""
    if _SHORT_LINK_RE.search(text):
        raise ValueError(
            "暂不支持抖音短链接（v.douyin.com），请在浏览器中打开该链接后，"
            "复制地址栏里 live.douyin.com/<数字> 形式的完整地址再添加"
        )
    saw_douyin_url = False
    for match in _DOUYIN_URL_RE.finditer(text):
        saw_douyin_url = True
        rid = _rid_from_douyin_url(match.group(0))
        if rid:
            return rid
    param = _LIVE_RID_PARAM_RE.search(text)
    if param and "douyin.com" in text.lower():
        return param.group("rid")
    is_profile = _USER_PROFILE_RE.search(text) is not None
    if saw_douyin_url:
        if is_profile:
            raise ValueError(_USER_PROFILE_ERROR)
        raise ValueError("无法从链接中识别直播间 ID：链接路径中没有有效的直播间号，" + _RID_HINT)
    if is_profile:
        raise ValueError(_USER_PROFILE_ERROR)
    if "://" in text:
        host_match = _HOST_RE.search(text)
        detail = f"不支持的域名 {host_match.group(1)}" if host_match else "链接格式无法识别"
        raise ValueError(
            "无法从链接中识别直播间 ID："
            + detail
            + "，仅支持 live.douyin.com 或 www.douyin.com 的直播间链接"
        )
    return text


def validate_web_rid(value: str) -> str:
    """校验并规范化直播间 ID；允许直接粘贴抖音直播间链接。非法输入抛 ValueError。"""
    rid = _extract_web_rid((value or "").strip())
    if not rid:
        raise ValueError("直播间 ID 不能为空")
    if not _WEB_RID_RE.fullmatch(rid):
        raise ValueError(
            "直播间 ID 只能包含字母、数字、下划线、点和短横线，长度 1-64；"
            "也可以粘贴 live.douyin.com 的直播间链接"
        )
    return rid


def validate_display_name(value: str) -> str:
    """规范化显示名称；超长或含控制字符时拒绝。"""
    name = (value or "").strip()
    if len(name) > _MAX_DISPLAY_NAME_LEN:
        raise ValueError(f"显示名称不能超过 {_MAX_DISPLAY_NAME_LEN} 个字符")
    if any(ord(ch) < 32 for ch in name):
        raise ValueError("显示名称不能包含控制字符")
    return name


@dataclass
class Room:
    id: Optional[int] = None
    web_rid: str = ""
    display_name: str = ""
    anchor_id: str = ""
    # 公开主播昵称（与 sec_uid 分别持久化；昵称不是唯一身份标识）。
    nickname: str = ""
    enabled: bool = True
    # 独立的主播级自动策略：自动监控、自动录制与暂停状态互不复用。
    auto_monitor: bool = True
    auto_record: bool = True
    monitor_paused: bool = False
    state: RoomState = field(default_factory=RoomState)
