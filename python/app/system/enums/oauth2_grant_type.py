"""OAuth2 授权方式，对应 Java OAuth2GrantTypeEnum。"""

from __future__ import annotations

OAUTH2_GRANT_TYPE_PASSWORD = "password"  # 密码模式
OAUTH2_GRANT_TYPE_AUTHORIZATION_CODE = "authorization_code"  # 授权码模式
OAUTH2_GRANT_TYPE_IMPLICIT = "implicit"  # 简化模式
OAUTH2_GRANT_TYPE_CLIENT_CREDENTIALS = "client_credentials"  # 客户端模式
OAUTH2_GRANT_TYPE_REFRESH_TOKEN = "refresh_token"  # 刷新模式
