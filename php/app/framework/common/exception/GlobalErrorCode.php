<?php

declare(strict_types=1);

namespace app\framework\common\exception;

/**
 * 全局错误码，取值见 Java GlobalErrorCodeConstants，只列出已用到的项。
 */
final class GlobalErrorCode
{
    public static function badRequest(): ErrorCode
    {
        return new ErrorCode(400, '请求参数不正确');
    }

    public static function unauthorized(): ErrorCode
    {
        return new ErrorCode(401, '账号未登录');
    }

    public static function forbidden(): ErrorCode
    {
        return new ErrorCode(403, '没有该操作权限');
    }

    public static function notFound(): ErrorCode
    {
        return new ErrorCode(404, '请求未找到');
    }

    public static function methodNotAllowed(): ErrorCode
    {
        return new ErrorCode(405, '请求方法不正确');
    }

    /** 限流触发（protection 的 RateLimiter）。 */
    public static function tooManyRequests(): ErrorCode
    {
        return new ErrorCode(429, '请求过于频繁，请稍后重试');
    }

    public static function internalServerError(): ErrorCode
    {
        return new ErrorCode(500, '系统异常');
    }

    public static function notImplemented(): ErrorCode
    {
        return new ErrorCode(501, '功能未实现/未开启');
    }

    /** 幂等拦截（protection 的 Idempotent）。 */
    public static function repeatedRequests(): ErrorCode
    {
        return new ErrorCode(900, '重复请求，请稍后重试');
    }
}
