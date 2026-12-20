<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 站内信模板的类型（NotifyTemplateTypeEnum）。
 */
final class NotifyTemplateType
{
    /** 系统消息。 */
    public const int SYSTEM_MESSAGE = 2;
    /** 通知消息。 */
    public const int NOTIFICATION_MESSAGE = 1;
}
