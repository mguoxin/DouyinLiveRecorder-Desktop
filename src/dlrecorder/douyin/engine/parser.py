"""把上游抖音引擎适配为本项目的解析器接口。"""
from __future__ import annotations

import logging
from typing import Callable, Optional

from ..parser import DouyinParser, ParseDetail, RoomProbe
from ...domain.states import ParseResult
from ...infrastructure.credential_store import CredentialError
from ...infrastructure.http_client import HttpClient, UrllibHttpClient
from ...infrastructure.proxy import ProxySettings
from .douyin import (
    DEFAULT_QUALITY,
    EngineError,
    RiskControlError,
    RoomSnapshot,
    RoomUnavailableError,
    StreamInfoMissingError,
    parse_room_snapshot,
)

logger = logging.getLogger(__name__)

SnapshotProvider = Callable[..., RoomSnapshot]
CookieProvider = Callable[[], Optional[str]]


class EngineDouyinParser(DouyinParser):
    """基于上游引擎（web enter + a_bogus）的抖音解析器。

    主链路通过 ``webcast/room/web/enter`` 接口获取小体积 JSON；失败时可回退到
    注入的旧页面解析器（第二数据源）。两类错误不混淆：

    - 风控（空响应/非 JSON）→ ``RISK_CONTROL``，监控按间隔重试；
    - 直播中却无流地址 / 房间数据缺失 → ``API_MALFORMED``，不标记为直播。

    清晰度和 Cookie 可在运行时更新（设置界面修改后立即生效，下一次解析使用）。
    """

    def __init__(
        self,
        *,
        quality: str = DEFAULT_QUALITY,
        timeout_s: float = 10.0,
        fallback: Optional[DouyinParser] = None,
        snapshot_provider: Optional[SnapshotProvider] = None,
        cookie_provider: Optional[CookieProvider] = None,
        http_client: Optional[HttpClient] = None,
        proxy: Optional[ProxySettings] = None,
        profile_probe_live: bool = True,
    ) -> None:
        self._quality = quality
        self._timeout_s = timeout_s
        self._fallback = fallback
        self._snapshot = snapshot_provider or parse_room_snapshot
        self._cookie_provider = cookie_provider
        self._cookie_override: Optional[str] = None
        self._cookie_overridden = False
        self._proxy = proxy
        # 主页解析时是否顺带探测直播状态；离线测试可关闭以避免真实请求。
        self._profile_probe_live = profile_probe_live
        # 用户主页解析使用标准库客户端，沿用同一代理快照；可注入以便离线测试。
        self._profile_http = (
            http_client
            if http_client is not None
            else UrllibHttpClient(proxy=proxy)
        )

    def set_quality(self, quality: str) -> None:
        """更新清晰度；``OD`` 不可用时引擎会自动降级到其他档位。"""
        text = (quality or "").strip().upper()
        if not text:
            raise ValueError("清晰度不能为空")
        self._quality = text

    def set_cookie(self, cookie: Optional[str]) -> None:
        """更新（或清除）Cookie；空值表示按匿名访问。"""
        text = (cookie or "").strip()
        self._cookie_override = text or None
        self._cookie_overridden = True
        if text:
            logger.info("抖音解析 Cookie 已更新（长度=%s）", len(text))
        else:
            logger.info("抖音解析已切换为匿名访问")

    def _current_cookie(self) -> Optional[str]:
        """读取当前 Cookie；凭据不可用时回退匿名（Cookie 仅为可选增强）。"""
        if self._cookie_overridden:
            return self._cookie_override
        if self._cookie_provider is None:
            return None
        try:
            return self._cookie_provider()
        except CredentialError as exc:
            logger.warning(
                "抖音 Cookie 不可用（%s），本次按匿名请求继续",
                getattr(exc, "kind", "unknown"),
            )
            return None

    def fetch_and_parse(self, web_rid: str) -> tuple[ParseResult, Optional[int]]:
        detail = self.fetch_and_parse_detail(web_rid)
        return detail.result, detail.status

    def probe_room(self, web_rid: str) -> RoomProbe:
        """探测房间是否存在及当前状态。

        只有明确取到房间数据时才返回 ``exists=True``；风控、网络失败或
        接口未返回数据一律返回 ``exists=None``，由调用方提示“暂时无法确认”，
        绝不把可访问但未开播/受限的直播间判定为不存在。
        """
        from .douyin import (
            EngineError,
            RiskControlError,
            RoomUnavailableError,
            fetch_room_data,
        )

        rid = (web_rid or "").strip()
        if not rid:
            return RoomProbe(exists=None, error_kind="invalid", error="web_rid 不能为空")
        try:
            data = fetch_room_data(
                rid,
                cookie=self._current_cookie(),
                timeout_s=self._timeout_s,
                proxy=self._proxy,
            )
        except RiskControlError as exc:
            return RoomProbe(exists=None, error_kind="risk_control", error=str(exc))
        except RoomUnavailableError as exc:
            return RoomProbe(exists=None, error_kind="unavailable", error=str(exc))
        except EngineError as exc:
            return RoomProbe(exists=None, error_kind="network", error=str(exc))
        except Exception as exc:  # noqa: BLE001 - 探测失败不应中断识别流程
            logger.warning("房间探测异常 web_rid=%s", rid, exc_info=True)
            return RoomProbe(exists=None, error_kind="error", error=str(exc))
        try:
            status = int(data.get("status"))
        except (TypeError, ValueError):
            status = None
        return RoomProbe(
            exists=True,
            status=status,
            anchor_name=str(data.get("anchor_name") or ""),
            title=str(data.get("title") or ""),
            room_id=str(data.get("id_str") or data.get("roomId") or data.get("id") or ""),
        )

    def resolve_user_by_identifier(self, identifier: str, kind: str):
        """按抖音号（unique_id）或 UID 反查公开资料。

        平台没有稳定的免登录反查接口；失败时抛出 ``UserProfileError``，
        由统一入口解析转为明确的能力边界提示，不伪造结果。
        """
        from ..profile import resolve_user_by_identifier

        return resolve_user_by_identifier(
            identifier,
            kind=kind,
            http_client=self._profile_http,
            cookie=self._current_cookie(),
            timeout_s=self._timeout_s,
            proxy=self._proxy,
            probe_live=self._profile_probe_live,
        )

    def expand_short_link(self, url: str):
        """安全展开抖音短链（限制跳转次数、校验每一跳域名）。"""
        from ..entry_resolver import expand_short_url

        return expand_short_url(
            url,
            proxy=self._proxy,
            timeout_s=min(max(self._timeout_s, 3.0), 10.0),
        )

    def fetch_page(self, url: str):
        """安全抓取抖音站内页面（用于推荐页/搜索页候选提取）。"""
        from ..entry_resolver import fetch_douyin_page

        return fetch_douyin_page(
            url,
            proxy=self._proxy,
            timeout_s=min(max(self._timeout_s, 3.0), 10.0),
            cookie=self._current_cookie(),
        )

    def resolve_user_profile_detail(self, value: str):
        """解析用户主页链接，返回含昵称/抖音号/room_id/直播状态的公开资料。"""
        from ..profile import resolve_user_profile

        profile = resolve_user_profile(
            value,
            http_client=self._profile_http,
            cookie=self._current_cookie(),
            timeout_s=self._timeout_s,
            proxy=self._proxy,
            probe_live=self._profile_probe_live,
        )
        logger.info(
            "用户主页解析结果 sec_uid=%s 昵称=%s 抖音号=%s 直播状态=%s 缺失字段=%s",
            profile.sec_uid,
            profile.nickname or "-",
            profile.web_rid or "-",
            profile.live_status,
            ",".join(profile.missing_fields) or "-",
        )
        return profile

    def resolve_user_profile(self, value: str) -> str:
        """把用户主页链接解析为抖音号（unique_id / short_id）。

        失败时抛出 ``UserProfileError``（ValueError），不会把“未开播”当成无效链接。
        """
        from ..profile import UserProfileError, construct_live_url, describe_kind

        profile = self.resolve_user_profile_detail(value)
        if profile.web_rid:
            logger.info(
                "用户主页已解析为抖音号 %s（直播间地址 %s）",
                profile.web_rid,
                construct_live_url(profile.web_rid),
            )
            return profile.web_rid
        reason = describe_kind(profile.kind)
        raise UserProfileError(
            "已识别主播主页（sec_uid={}，昵称={}），但未能取得可监控的抖音号"
            "（unique_id/short_id）。原因：{}。"
            "注意：主播未开播不代表用户主页链接无效；可稍后重试，"
            "或在设置中配置 Cookie 作为可选增强。".format(
                profile.sec_uid,
                profile.nickname or "未取得",
                reason,
            )
        )

    def _snapshot_with_anonymous_fallback(self, rid: str, cookie: Optional[str]):
        """Cookie 请求失败（失效/风控/HTTP 错误）时用匿名请求重试一次。"""
        try:
            return self._snapshot(
                rid,
                quality=self._quality,
                cookie=cookie,
                timeout_s=self._timeout_s,
                proxy=self._proxy,
            )
        except EngineError as exc:
            if not cookie or isinstance(
                exc, (RoomUnavailableError, StreamInfoMissingError)
            ):
                raise
            logger.warning(
                "已配置 Cookie 的请求失败（%s），回退匿名重试 web_rid=%s",
                type(exc).__name__,
                rid,
            )
            return self._snapshot(
                rid,
                quality=self._quality,
                cookie=None,
                timeout_s=self._timeout_s,
                proxy=self._proxy,
            )

    def fetch_and_parse_detail(self, web_rid: str) -> ParseDetail:
        rid = (web_rid or "").strip()
        if not rid:
            raise ValueError("web_rid 不能为空")

        cookie = self._current_cookie()
        try:
            snapshot = self._snapshot_with_anonymous_fallback(rid, cookie)
        except (RiskControlError, RoomUnavailableError, StreamInfoMissingError) as e:
            detail = self._try_fallback(rid, e)
            if detail is not None:
                return detail
            if isinstance(e, RiskControlError):
                if cookie:
                    logger.warning(
                        "抖音风控 web_rid=%s：%s；已配置 Cookie 仍被风控，"
                        "请检查 Cookie 是否失效，或在设置中清除后重试",
                        rid,
                        e,
                    )
                else:
                    logger.warning(
                        "抖音风控 web_rid=%s：%s；监控将按间隔自动重试", rid, e
                    )
                return ParseDetail(ParseResult.RISK_CONTROL)
            logger.warning("抖音解析失败 web_rid=%s：%s", rid, e)
            return ParseDetail(ParseResult.API_MALFORMED)
        except EngineError as e:
            # 传输层/HTTP 状态失败：不覆盖已确认的直播状态。
            detail = self._try_fallback(rid, e)
            if detail is not None:
                return detail
            logger.warning("抖音请求失败 web_rid=%s：%s", rid, e)
            return ParseDetail(ParseResult.NETWORK_ERROR)

        stream_url = snapshot.flv_url or snapshot.hls_url
        logger.debug(
            "抖音解析成功 web_rid=%s status=%s quality=%s 流地址=%s",
            rid,
            snapshot.status,
            snapshot.quality,
            "有" if stream_url else "无",
        )
        return ParseDetail(
            result=ParseResult.SUCCESS,
            status=snapshot.status,
            stream_url=stream_url,
            anchor_name=snapshot.anchor_name,
            title=getattr(snapshot, "title", ""),
            cover_url=getattr(snapshot, "cover_url", "") if snapshot.status == 2 else "",
            avatar_url=getattr(snapshot, "avatar_url", ""),
        )

    def _try_fallback(self, web_rid: str, cause: Exception) -> Optional[ParseDetail]:
        """主链路失败时尝试第二数据源；只有拿到确定结果才采用。"""
        if self._fallback is None:
            return None
        try:
            detail = self._fallback.fetch_and_parse_detail(web_rid)
        except Exception:  # noqa: BLE001 - 回退失败不应掩盖主链路错误
            logger.debug("回退解析器异常 web_rid=%s", web_rid, exc_info=True)
            return None
        if detail.result == ParseResult.SUCCESS:
            logger.info("主解析失败（%s），已由页面解析回退成功 web_rid=%s", cause, web_rid)
            return detail
        return None
