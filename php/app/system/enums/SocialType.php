<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 社交平台的类型（SocialTypeEnum）。
 */
final class SocialType
{
    /** Gitee。 */
    public const int GITEE = 10;
    /** 钉钉。 */
    public const int DINGTALK = 20;
    /** 企业微信。 */
    public const int WECHAT_ENTERPRISE = 30;
    /** 微信公众平台。 */
    public const int WECHAT_MP = 31;
    /** 微信开放平台。 */
    public const int WECHAT_OPEN = 32;
    /** 微信小程序。 */
    public const int WECHAT_MINI_PROGRAM = 34;
    /** 支付宝小程序。 */
    public const int ALIPAY_MINI_PROGRAM = 40;
    /** QQ。 */
    public const int QQ = 50;
    /** 新浪微博。 */
    public const int WEIBO = 60;

    /** @var list<int> 全部取值（@InEnum 校验用）。 */
    public const array ARRAYS = [
        self::GITEE, self::DINGTALK, self::WECHAT_ENTERPRISE, self::WECHAT_MP, self::WECHAT_OPEN,
        self::WECHAT_MINI_PROGRAM, self::ALIPAY_MINI_PROGRAM, self::QQ, self::WEIBO,
    ];
}
