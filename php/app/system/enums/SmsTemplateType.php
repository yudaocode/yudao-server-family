<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 短信模板的类型（SmsTemplateTypeEnum）。
 */
final class SmsTemplateType
{
    /** 验证码。 */
    public const int VERIFICATION_CODE = 1;
    /** 通知。 */
    public const int NOTICE = 2;
    /** 营销。 */
    public const int PROMOTION = 3;
}
