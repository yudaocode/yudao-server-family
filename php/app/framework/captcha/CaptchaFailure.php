<?php

declare(strict_types=1);

namespace app\framework\captcha;

/**
 * AJ RepCodeEnum 的失败响应（repCode、repMsg）。
 */
final class CaptchaFailure extends \RuntimeException
{
    public function __construct(
        public readonly string $repCode,
        public readonly string $repMsg,
    ) {
        parent::__construct($repCode . ' ' . $repMsg);
    }

    public static function invalid(): self
    {
        return new self('6110', CaptchaEngine::CAPTCHA_INVALID);
    }

    public static function coordinate(): self
    {
        return new self('6111', '验证失败');
    }

    public static function generateFailed(): self
    {
        return new self('6112', '获取验证码失败,请联系管理员');
    }
}
