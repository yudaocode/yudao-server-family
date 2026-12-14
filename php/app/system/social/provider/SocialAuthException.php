<?php

declare(strict_types=1);

namespace app\system\social\provider;

/**
 * 授权失败（JustAuth 失败的 AuthResponse）。message 已带 JustAuth 的「 [SOURCE]」后缀（带时），service 按 Java 的
 * SOCIAL_USER_AUTH_FAILURE 把它作为原因返回；status 只用于日志。
 */
final class SocialAuthException extends \RuntimeException
{
    /** JustAuth AuthResponseStatus 中用到的项。 */
    public const int FAILURE = 5000;
    public const int PARAMETER_INCOMPLETE = 5002;
    public const int UNIDENTIFIED_PLATFORM = 5005;
    public const int ILLEGAL_REDIRECT_URI = 5006;
    public const int ILLEGAL_CODE = 5008;
    public const int ILLEGAL_STATE = 5009;

    /**
     * @param bool $userIdentityMissing 取用户信息这一步平台返回了错误对象、没有用户标识：日志按平台错误记，返回给调用方的
     *                                  原因仍是 Java 的「未获取到用户标识」（JustAuth 不校验这一步，Java 先记 2000 再拒绝）
     */
    public function __construct(public readonly int $status, string $message, public readonly bool $userIdentityMissing = false)
    {
        parent::__construct($message);
    }

    /**
     * 取用户信息的响应是平台错误对象：message 为本地文案与平台错误码（加平台后缀），status 为 FAILURE。
     */
    public static function userInfoFailure(string $message, SocialSource $source): self
    {
        return new self(self::FAILURE, $message . ' [' . $source->sourceName() . ']', true);
    }

    /**
     * AuthResponseStatus 的文案加平台后缀。
     */
    public static function status(int $status, string $message, SocialSource $source): self
    {
        return new self($status, $message . ' [' . $source->sourceName() . ']');
    }

    /**
     * new AuthException(errorMsg, source)。
     */
    public static function failure(string $message, SocialSource $source): self
    {
        return self::status(self::FAILURE, $message, $source);
    }
}
