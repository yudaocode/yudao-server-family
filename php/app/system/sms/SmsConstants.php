<?php

declare(strict_types=1);

namespace app\system\sms;

/**
 * 短信用到的常量：日志里遮蔽后的验证码、认证验证码模板的参数名。渠道、模板审核状态、发送与接收状态、验证码场景
 * 等枚举在 app/system/enums/。
 */
final class SmsConstants
{
    /**
     * 短信日志里遮蔽后的验证码（日志的正文与参数只存它，渠道收到原值）。
     */
    public const string MASKED_VALUE = '******';

    /**
     * 认证验证码模板的参数名（SmsCodeServiceImpl#sendSmsCode 的 "code"）。
     */
    public const string CODE_PARAM = 'code';
}
