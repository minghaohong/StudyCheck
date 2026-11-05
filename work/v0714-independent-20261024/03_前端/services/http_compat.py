"""Windows 虚拟机友好的 HTTP 访问层。

鸿蒙宿主中的 Windows 虚拟机可能同时存在失效的系统代理和可用的 NAT
直连出口。标准 ``urllib.request.urlopen`` 只会遵循系统代理，因而会出现
同一台机器上浏览器能上网、StudyCheck 部分接口不能上网的情况。

本模块提供「系统代理 ↔ 无代理直连」双路兜底：

- StudyCheck 官方后端域名/IP **直连优先**：学生机上开着的本地代理（梯子）
  节点间歇性抽风（``HTTP CONNECT failed with status 502`` 之类），而后端是
  国内服务器，直连更稳；直连失败再退回系统代理。
- 其余域名保持「系统代理优先，建连失败再直连」，不影响需要代理出境的访问。
- 换路重试时必须重建一份干净的 ``Request``：``ProxyHandler.proxy_open`` 会
  通过 ``Request.set_proxy`` 把 ``req.host`` 改写成代理地址、原主机塞进
  ``req._tunnel_host``；拿着被改写过的对象去“直连”，实际还是在拨代理，
  等于没有兜底。

HTTP 业务错误（4xx/5xx）不会换路重放。
"""

from __future__ import annotations

import os
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit


_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# 官方后端（国内服务器）：直连优先。域名与回源 IP 都要覆盖，
# DNS 被本地代理的 fake-IP 劫持时按 IP 直连仍可绕开。
DIRECT_FIRST_HOSTS = frozenset({"xn--0trse316ksta.top", "124.221.116.108"})


def _install_no_proxy_bypass() -> None:
    """把后端域名/IP 并入 NO_PROXY。

    仅靠本模块的双路兜底之外，进程里还有零星 ``urllib.request.urlopen``
    直调（如模块更新）。这些调用点同样不该被本地代理拖垮。

    只在**环境变量代理**（HTTP_PROXY/HTTPS_PROXY，本地梯子的典型形态）存在时
    才追加：Windows 上代理若来自注册表，``getproxies_environment()`` 一旦因
    NO_PROXY 返回非空字典就会整体遮蔽注册表代理（getproxies 取 env 优先），
    反而把用户仅有的出境代理拆掉。注册表代理场景交由下面的直连优先兜底。
    """
    env_proxy = any(
        os.environ.get(key, "").strip()
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")
    )
    if not env_proxy:
        return
    additions = sorted(DIRECT_FIRST_HOSTS)
    for key in ("NO_PROXY", "no_proxy"):
        entries = [item.strip() for item in os.environ.get(key, "").split(",") if item.strip()]
        merged = entries + [item for item in additions if item not in entries]
        os.environ[key] = ",".join(merged)


_install_no_proxy_bypass()


def _target_host(request: urllib.request.Request | str) -> str:
    url = request.full_url if isinstance(request, urllib.request.Request) else str(request)
    return (urlsplit(url).hostname or "").strip().lower()


def _clone_request(request: urllib.request.Request | str) -> urllib.request.Request:
    """重建一份未被代理改写过的请求对象。

    ``ProxyHandler`` 失败后原对象的 ``host``/``_tunnel_host``/``type``
    已被改写成“发往代理”的形态，必须按原始 URL 重新构造才能真正直连。
    """
    if not isinstance(request, urllib.request.Request):
        return urllib.request.Request(str(request))
    fresh = urllib.request.Request(request.full_url, data=request.data, method=request.get_method())
    for header, value in request.headers.items():
        fresh.add_header(header, value)
    for header, value in request.unredirected_hdrs.items():
        fresh.add_unredirected_header(header, value)
    return fresh


def urlopen(request: urllib.request.Request | str, timeout: float = 10.0) -> Any:
    """双路访问：任一路建连失败自动换路重试一次（请求对象按原 URL 重建）。"""
    direct_first = _target_host(request) in DIRECT_FIRST_HOSTS
    attempts = (
        (_DIRECT_OPENER.open, "直连", urllib.request.urlopen, "系统代理")
        if direct_first
        else (urllib.request.urlopen, "系统代理", _DIRECT_OPENER.open, "直连")
    )
    open_first, label_first, open_second, label_second = attempts
    try:
        return open_first(_clone_request(request), timeout=timeout)
    except urllib.error.HTTPError:
        # 已经到达服务器；业务性 HTTP 错误不应换路重放。
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as first_error:
        try:
            return open_second(_clone_request(request), timeout=timeout)
        except urllib.error.HTTPError:
            raise
        except Exception as second_error:
            # 保留两条路径的线索，便于虚拟机用户自查出口。
            raise urllib.error.URLError(
                f"{label_first}网络失败：{first_error}；{label_second}也失败：{second_error}"
            ) from second_error
