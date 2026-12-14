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

    public function __construct(public readonly int $status, string $message)
    {
        parent::__construct($message);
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
