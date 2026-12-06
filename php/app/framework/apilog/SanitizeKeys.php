<?php

declare(strict_types=1);

namespace app\framework\apilog;

/**
 * 日志请求参数里一律删除的键（ApiAccessLogFilter#SANITIZE_KEYS，区分大小写），以及在 Java 注解之外有意多删的键。
 */
final class SanitizeKeys
{
    public const array DEFAULT = [
        'password', 'token', 'accessToken', 'refreshToken', 'refresh_token',
        'oldPassword', 'newPassword', 'secret', 'clientSecret', 'client_secret',
        'apiKey', 'apiSecret', 'accessKey', 'accessSecret', 'privateKey', 'privateKeyPassphrase',
    ];

    /**
     * 有意多删的键（同 Go 第 13 节；能看 API 日志的权限与这些接口的权限相互独立，Java 会原样记下）：
     * - 参数配置的创建与修改不记 value：可能是不可见配置里的凭据；
     * - 文件登记不记 url：前端直传后登记的地址可能带预签名查询串；
     * - 社交授权码与 state、客户端密钥、批量删除的访问令牌、短信验证码。
     *
     * 键为「HTTP 方法 + 空格 + 路径」。只用于脱敏，与是否匹配到处理器无关。
     */
    public const array FAMILY = [
        'POST /admin-api/infra/config/create' => ['value'],
        'PUT /admin-api/infra/config/update' => ['value'],
        'POST /admin-api/infra/file/create' => ['url'],
        'POST /app-api/infra/file/create' => ['url'],
        'POST /admin-api/system/auth/login' => ['socialCode', 'socialState'],
        'POST /admin-api/system/auth/social-login' => ['code', 'state'],
        'POST /admin-api/system/social-user/bind' => ['code', 'state'],
        'POST /admin-api/system/social-client/create' => ['clientSecret'],
        'PUT /admin-api/system/social-client/update' => ['clientSecret'],
        'POST /admin-api/system/oauth2-client/create' => ['secret'],
        'PUT /admin-api/system/oauth2-client/update' => ['secret'],
        'DELETE /admin-api/system/oauth2-token/delete-list' => ['accessTokens'],
        'POST /admin-api/system/auth/sms-login' => ['code'],
        'POST /admin-api/system/auth/reset-password' => ['code'],
    ];

    /**
     * @param list<string> $extra
     */
    public static function isSanitizeKey(string $key, array $extra): bool
    {
        return in_array($key, $extra, true) || in_array($key, self::DEFAULT, true);
    }

    /**
     * 有意多删的键：方法与路径正好登记时取该项；否则按规整后的路径取所有同路径规则的键（过滤器提前结束、404、405
     * 时同样要删），按路径与键排序。
     *
     * @return list<string>
     */
    public static function family(string $method, string $path): array
    {
        $method = $method === 'HEAD' ? 'GET' : $method;
        $exact = self::FAMILY[$method . ' ' . $path] ?? null;
        if ($exact !== null) {
            return $exact;
        }
        $path = self::cleanPath($path);
        $keys = [];
        foreach (self::FAMILY as $route => $routeKeys) {
            if (explode(' ', $route, 2)[1] === $path) {
                array_push($keys, ...$routeKeys);
            }
        }
        $keys = array_values(array_unique($keys));
        sort($keys);

        return $keys;
    }

    /**
     * Go path.Clean：合并重复斜杠，处理 `.`、`..`，去掉结尾斜杠。
     */
    public static function cleanPath(string $path): string
    {
        $parts = [];
        foreach (explode('/', $path) as $part) {
            if ($part === '' || $part === '.') {
                continue;
            }
            if ($part === '..') {
                array_pop($parts);
                continue;
            }
            $parts[] = $part;
        }

        return '/' . implode('/', $parts);
    }
}
