<?php

declare(strict_types=1);

namespace tests\Unit\system\mail;

use app\system\mail\smtp\SmtpClock;

/**
 * 受控时钟：只在测试显式推进时走动。
 */
final class ControlledClock implements SmtpClock
{
    public function __construct(public float $now = 0.0) {}

    public function now(): float
    {
        return $this->now;
    }

    public function advance(float $seconds): void
    {
        $this->now += $seconds;
    }
}
