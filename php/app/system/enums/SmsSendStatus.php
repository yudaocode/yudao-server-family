<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 短信的发送状态（SmsSendStatusEnum）。
 */
final class SmsSendStatus
{
    /** 初始化。 */
    public const int INIT = 0;
    /** 发送成功。 */
    public const int SUCCESS = 10;
    /** 发送失败。 */
    public const int FAILURE = 20;
    /** 不发送。 */
    public const int IGNORE = 30;
}
