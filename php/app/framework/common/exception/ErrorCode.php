<?php

declare(strict_types=1);

namespace app\framework\common\exception;

/**
 * 错误码，数值与文案与 Java ErrorCode 一致。
 */
final readonly class ErrorCode
{
    public function __construct(
        public int $code,
        public string $msg,
    ) {}
}
