<?php

declare(strict_types=1);

namespace app\system\mail\smtp;

/**
 * SMTP 投递计时用的单调时钟（秒）。整封与各步骤的截止都是这个时钟上的绝对时刻；测试可换成受控时钟。
 */
interface SmtpClock
{
    public function now(): float;
}
