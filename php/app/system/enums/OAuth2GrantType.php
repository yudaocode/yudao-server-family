<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * OAuth2 的授权类型（OAuth2GrantTypeEnum）。
 */
final class OAuth2GrantType
{
    /** 密码模式。 */
    public const string PASSWORD = 'password';
    /** 授权码模式。 */
    public const string AUTHORIZATION_CODE = 'authorization_code';
    /** 简化模式。 */
    public const string IMPLICIT = 'implicit';
    /** 客户端模式。 */
    public const string CLIENT_CREDENTIALS = 'client_credentials';
    /** 刷新模式。 */
    public const string REFRESH_TOKEN = 'refresh_token';
}
