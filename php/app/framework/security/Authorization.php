<?php

declare(strict_types=1);

namespace app\framework\security;

/**
 * 令牌的请求头与参数名（yudao.security.token-header / token-parameter）及取值规则。
 */
final class Authorization
{
    public const string TOKEN_HEADER = 'Authorization';
    public const string TOKEN_PARAMETER = 'token';
    public const string TENANT_ID_HEADER = 'tenant-id';
    public const string VISIT_TENANT_ID_HEADER = 'visit-tenant-id';
    public const string VISIT_TENANT_PERMISSION = 'system:tenant:visit';

    /**
     * Java SecurityFrameworkUtils#obtainAuthorization：先取请求头，为空再取参数；没有可见字符时返回空串；
     * 含 `Bearer ` 时取其后的部分并去掉首尾空白，否则原样返回。
     */
    public static function obtain(string $header, string $parameter): string
    {
        $token = $header !== '' ? $header : $parameter;
        if (trim($token) === '') {
            return '';
        }
        $index = strpos($token, 'Bearer ');
        if ($index !== false) {
            return trim(substr($token, $index + 7));
        }

        return $token;
    }
}
