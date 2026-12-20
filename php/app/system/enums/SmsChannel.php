<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 短信渠道的编码（SmsChannelEnum）。
 */
final class SmsChannel
{
    /** 调试（钉钉）。 */
    public const string DEBUG_DING_TALK = 'DEBUG_DING_TALK';
    /** 阿里云。 */
    public const string ALIYUN = 'ALIYUN';
    /** 腾讯云。 */
    public const string TENCENT = 'TENCENT';
    /** 华为云。 */
    public const string HUAWEI = 'HUAWEI';
    /** 七牛云。 */
    public const string QINIU = 'QINIU';

    /** @var list<string> 全部编码，按 Java 声明顺序。 */
    public const array ARRAYS = [self::DEBUG_DING_TALK, self::ALIYUN, self::TENCENT, self::HUAWEI, self::QINIU];
}
