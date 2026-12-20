<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 短信模板的审核状态（SmsTemplateAuditStatusEnum）。
 */
final class SmsTemplateAuditStatus
{
    /** 审核中。 */
    public const int CHECKING = 1;
    /** 审核通过。 */
    public const int SUCCESS = 2;
    /** 审核不通过。 */
    public const int FAIL = 3;
}
