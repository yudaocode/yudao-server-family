"""对应 Java yudao-spring-boot-starter-security：登录用户、安全后端协议（由 system 实现、在 app.main 装配注入）与
路由的访问规则。请求级的认证与租户守卫见 app.framework.web.security。"""

from app.framework.security.access import (
    AUTHENTICATED,
    PATH_PERMIT_ALL_TENANT_IGNORE,
    PERMIT_ALL,
    PERMIT_ALL_TENANT_IGNORE,
    Access,
    ant_match,
    expected_user_type,
    is_api_path,
    require_permission,
)
from app.framework.security.backend import (
    TENANT_ID_HEADER,
    TOKEN_HEADER,
    TOKEN_PARAMETER,
    TOKEN_TYPE,
    USER_TYPE_ADMIN,
    USER_TYPE_MEMBER,
    VISIT_TENANT_ID_HEADER,
    VISIT_TENANT_PERMISSION,
    LoginUser,
    SecurityBackend,
    obtain_authorization,
)

__all__ = [
    "AUTHENTICATED",
    "PATH_PERMIT_ALL_TENANT_IGNORE",
    "PERMIT_ALL",
    "PERMIT_ALL_TENANT_IGNORE",
    "TENANT_ID_HEADER",
    "TOKEN_HEADER",
    "TOKEN_PARAMETER",
    "TOKEN_TYPE",
    "USER_TYPE_ADMIN",
    "USER_TYPE_MEMBER",
    "VISIT_TENANT_ID_HEADER",
    "VISIT_TENANT_PERMISSION",
    "Access",
    "LoginUser",
    "SecurityBackend",
    "ant_match",
    "expected_user_type",
    "is_api_path",
    "obtain_authorization",
    "require_permission",
]
