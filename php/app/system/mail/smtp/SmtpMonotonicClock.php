<?php

declare(strict_types=1);

namespace app\system\mail\smtp;

/**
 * 默认时钟：hrtime（单调，不受系统时间调整影响）。
 */
final class SmtpMonotonicClock implements SmtpClock
{
    public function now(): float
    {
        return hrtime(true) / 1e9;
    }
}
