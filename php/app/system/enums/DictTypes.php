<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * system 模块的字典类型（Java system DictTypeConstants），Excel 字典列与导入用。
 */
final class DictTypes
{
    public const string USER_TYPE = 'user_type';
    public const string COMMON_STATUS = 'common_status';
    public const string USER_SEX = 'system_user_sex';
    public const string DATA_SCOPE = 'system_data_scope';
    public const string LOGIN_TYPE = 'system_login_type';
    public const string LOGIN_RESULT = 'system_login_result';
    public const string SMS_CHANNEL_CODE = 'system_sms_channel_code';
    public const string SMS_TEMPLATE_TYPE = 'system_sms_template_type';
    public const string SMS_SEND_STATUS = 'system_sms_send_status';
    public const string SMS_RECEIVE_STATUS = 'system_sms_receive_status';
}
