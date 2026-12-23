"""路由在 API 访问日志里的元数据：Java 控制器类上的 @Tag(name)、方法上的 @Operation(summary) 与 @ApiAccessLog
（ApiAccessLogFilter#buildApiAccessLog）。表由 `tools/gen_apilog_routes.py` 从固定 Java 源码生成（`route_table.py`）；
固定 Java 源码以外的路由（代码生成器生成的模块）在装配时经 `register_routes` 登记。
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace

from app.framework.apilog.operate_type import OPERATE_CREATE, OPERATE_DELETE, OPERATE_GET, OPERATE_OTHER, OPERATE_UPDATE


@dataclass(frozen=True, slots=True)
class Route:
    # operate_module：@Tag.name
    module: str
    # operate_name：@Operation.summary
    name: str
    # @ApiAccessLog(operateType) 的第一个值；-1 表示按 HTTP 方法推断（operate_type_of）
    operate_type: int = -1
    # @ApiAccessLog(enable = false)：不记访问日志
    disabled: bool = False
    # @ApiAccessLog(requestEnable = false)：访问日志不记 request_params（错误日志照常记）
    request_disabled: bool = False
    # @ApiAccessLog(sanitizeKeys)：在默认敏感键之外再删除的键
    sanitize_keys: tuple[str, ...] = ()


# 没有 Java 元数据的路由（不应出现，tests/framework/test_apilog.py 检查每条已登记的路由都在表里）：按没有注解处理
UNKNOWN_ROUTE = Route("", "")

# 在 Java 注解之外有意多删的键（与 Go 参照 go/AGENTS.md 第 13 节相同）。能看 API 日志的权限与这些接口的权限相互独立，
# Java 这些接口没有 @ApiAccessLog(sanitizeKeys)，会原样记下：
#   - 参数配置的创建与修改不记 value：可能是不可见配置（visible=false）里的凭据；
#   - 文件登记不记 url：前端直传后登记的地址可能带预签名查询串或用户信息；
#   - 社交登录、绑定不记授权码与 state，社交客户端与 OAuth2 客户端的写入不记密钥，批量删除令牌不记令牌；
#   - 短信登录、找回密码不记短信验证码。
# 只用于脱敏，与是否匹配到处理器无关：认证、租户等过滤器提前结束时访问日志没有处理器信息，同样要删。
FAMILY_SANITIZE_KEYS: dict[str, tuple[str, ...]] = {
    "POST /admin-api/infra/config/create": ("value",),
    "PUT /admin-api/infra/config/update": ("value",),
    "POST /admin-api/infra/file/create": ("url",),
    "POST /app-api/infra/file/create": ("url",),
    "POST /admin-api/system/auth/login": ("socialCode", "socialState"),
    "POST /admin-api/system/auth/social-login": ("code", "state"),
    "POST /admin-api/system/social-user/bind": ("code", "state"),
    "POST /admin-api/system/social-client/create": ("clientSecret",),
    "PUT /admin-api/system/social-client/update": ("clientSecret",),
    "POST /admin-api/system/oauth2-client/create": ("secret",),
    "PUT /admin-api/system/oauth2-client/update": ("secret",),
    "DELETE /admin-api/system/oauth2-token/delete-list": ("accessTokens",),
    "POST /admin-api/system/auth/sms-login": ("code",),
    "POST /admin-api/system/auth/reset-password": ("code",),
}

# 展开成（路径, 键）并排序：未匹配路由时按路径查找，结果顺序固定
_SORTED_FAMILY_RULES = sorted(
    (route.partition(" ")[2], key) for route, keys in FAMILY_SANITIZE_KEYS.items() for key in keys
)


# Spring 路径末尾的 `**` 也匹配前缀本身（`/get/**` 匹配 `/get`），Starlette 为此另登记不带结尾段的路由；
# 接口文档里的路径不带 `:path`
_TAIL_ROUTES = {
    "/admin-api/infra/file/{configId}/get": "/admin-api/infra/file/{configId}/get/**",
    "/admin-api/infra/file/{configId}/get/{path}": "/admin-api/infra/file/{configId}/get/**",
}
_PATH_PARAM = re.compile(r"\{[^}:]+:path\}$")


def route_key(method: str, pattern: str) -> str:
    """路由表的键。HEAD 由 GET 映射处理（Spring 没有单独的 HEAD 映射），元数据按 GET 查；operate_type 仍按实际
    请求方法推断（HEAD 为 OTHER）。pattern 是 Starlette 的路由路径（含前缀，`{参数}` 与 Spring 写法相同，结尾的
    `{名字:path}` 对应 Spring 的 `**`）。"""
    pattern = _TAIL_ROUTES.get(pattern) or _PATH_PARAM.sub("**", pattern)
    return ("GET" if method == "HEAD" else method) + " " + pattern


# 经 register_routes 登记的路由元数据（键的写法同 route_table.ROUTES）
_REGISTERED: dict[str, Route] = {}


def register_routes(routes: Mapping[str, Route]) -> None:
    """登记 route_table 以外的路由元数据，如代码生成包 router.py 的 `API_ROUTES`（Java 控制器的 @Tag 与 @Operation
    文案），在 app/routes.py 注册路由时调用。键已在 route_table 里或登记过不同的值时报错，避免覆盖 Java 元数据。"""
    from app.framework.apilog.route_table import ROUTES

    for key, route in routes.items():
        if key in ROUTES or _REGISTERED.get(key, route) != route:
            raise ValueError(f"路由元数据重复登记：{key}")
        _REGISTERED[key] = route


def lookup_route(method: str, pattern: str) -> Route | None:
    """按 HTTP 方法与路由路径查 Java 路由的元数据（route_table，其次经 register_routes 登记的），并合入
    FAMILY_SANITIZE_KEYS。"""
    from app.framework.apilog.route_table import ROUTES

    key = route_key(method, pattern)
    route = ROUTES.get(key) or _REGISTERED.get(key)
    if route is None:
        return None
    extra = FAMILY_SANITIZE_KEYS.get(key, ())
    return replace(route, sanitize_keys=route.sanitize_keys + extra) if extra else route


def family_sanitize_keys(method: str, pattern: str | None, path: str) -> tuple[str, ...]:
    """过滤器阶段结束、还没有匹配处理器时的多删键，模块、操作名与 @ApiAccessLog 配置仍然不带：

    - 匹配到路由（pattern 非空）：按 HTTP 方法与路由路径取；
    - 没有匹配到路由（404、405）：按规整后的请求路径与规则里的路径逐个比较，
      不看方法，取所有同路径规则的键。只用于多删参数，不当作处理器元数据。
    """
    if pattern:
        return FAMILY_SANITIZE_KEYS.get(route_key(method, pattern), ())
    if not path:
        return ()
    cleaned = posixpath.normpath(path)
    if cleaned.startswith("//"):
        cleaned = "/" + cleaned.lstrip("/")
    keys: list[str] = []
    for rule_path, key in _SORTED_FAMILY_RULES:
        if rule_path == cleaned and key not in keys:
            keys.append(key)
    return tuple(keys)


def operate_type_of(route: Route, method: str) -> int:
    """ApiAccessLogFilter#parseOperateLogType：GET 查询、POST 新增、PUT 修改、DELETE 删除，其它方法为 OTHER。"""
    if route.operate_type >= 0:
        return route.operate_type
    return {"GET": OPERATE_GET, "POST": OPERATE_CREATE, "PUT": OPERATE_UPDATE, "DELETE": OPERATE_DELETE}.get(
        method, OPERATE_OTHER
    )
