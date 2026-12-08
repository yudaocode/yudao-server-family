<?php

declare(strict_types=1);

namespace app\system\sms;

/**
 * 短信的枚举值：渠道编码（SmsChannelEnum）、模板审核状态（SmsTemplateAuditStatusEnum）、发送与接收状态
 * （SmsSendStatusEnum、SmsReceiveStatusEnum）、验证码场景对应的模板编码（SmsSceneEnum）。
 */
final class SmsConstants
{
    public const string CHANNEL_DEBUG_DING_TALK = 'DEBUG_DING_TALK';
    public const string CHANNEL_ALIYUN = 'ALIYUN';
    public const string CHANNEL_TENCENT = 'TENCENT';
    public const string CHANNEL_HUAWEI = 'HUAWEI';
    public const string CHANNEL_QINIU = 'QINIU';

    /** @var list<string> */
    public const array CHANNELS = [
        self::CHANNEL_DEBUG_DING_TALK, self::CHANNEL_ALIYUN, self::CHANNEL_TENCENT, self::CHANNEL_HUAWEI, self::CHANNEL_QINIU,
    ];

    public const int AUDIT_CHECKING = 1;
    public const int AUDIT_SUCCESS = 2;
    public const int AUDIT_FAIL = 3;

    public const int SEND_STATUS_INIT = 0;
    public const int SEND_STATUS_SUCCESS = 10;
    public const int SEND_STATUS_FAILURE = 20;
    public const int SEND_STATUS_IGNORE = 30;

    public const int RECEIVE_STATUS_INIT = 0;
    public const int RECEIVE_STATUS_SUCCESS = 10;
    public const int RECEIVE_STATUS_FAILURE = 20;

    /**
     * 短信日志里遮蔽后的验证码（日志的正文与参数只存它，渠道收到原值）。
     */
    public const string MASKED_VALUE = '******';

    /**
     * 认证验证码模板的参数名（SmsCodeServiceImpl#sendSmsCode 的 "code"）。
     */
    public const string CODE_PARAM = 'code';

    /** @var array<int, string> */
    public const array SCENE_TEMPLATE_CODES = [
        1 => 'user-sms-login',
        2 => 'user-update-mobile',
        3 => 'user-update-password',
        4 => 'user-reset-password',
        5 => 'user-sms-register',
        21 => 'admin-sms-login',
        22 => 'admin-sms-register',
        23 => 'admin-reset-password',
    ];
}
