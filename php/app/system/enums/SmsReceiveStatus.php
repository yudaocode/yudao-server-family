<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 短信的接收状态（SmsReceiveStatusEnum）。
 */
final class SmsReceiveStatus
{
    /** 初始化。 */
    public const int INIT = 0;
    /** 接收成功。 */
    public const int SUCCESS = 10;
    /** 接收失败。 */
    public const int FAILURE = 20;
}
