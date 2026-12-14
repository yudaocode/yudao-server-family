<?php

declare(strict_types=1);

namespace app\system\social\provider;

/**
 * 社交平台（JustAuth AuthDefaultSource），取值为 Java SocialTypeEnum 的类型。
 *
 * ignore-check-redirect-uri、ignore-check-state 取 Java application-*.yaml 的 justauth.type.*（小程序另由 Java
 * AuthRequestFactory 强制打开）；Gitee、开放平台、QQ、微博没有 ignore-check-redirect-uri，管理端登录、绑定不传回调地址，
 * 与 Java 一样报 Illegal redirect uri。
 */
enum SocialSource: int
{
    case Gitee = 10;
    case DingTalkV2 = 20;
    case WeChatEnterprise = 30;
    case WeChatMp = 31;
    case WeChatOpen = 32;
    case WeChatMiniProgram = 34;
    case Alipay = 40;
    case QQ = 50;
    case Weibo = 60;

    /**
     * JustAuth 的 source 名，错误文案的后缀。
     */
    public function sourceName(): string
    {
        return match ($this) {
            self::Gitee => 'GITEE',
            self::DingTalkV2 => 'DINGTALK_V2',
            self::WeChatEnterprise => 'WECHAT_ENTERPRISE',
            self::WeChatMp => 'WECHAT_MP',
            self::WeChatOpen => 'WECHAT_OPEN',
            self::WeChatMiniProgram => 'WECHAT_MINI_PROGRAM',
            self::Alipay => 'ALIPAY',
            self::QQ => 'QQ',
            self::Weibo => 'WEIBO',
        };
    }

    public function ignoreCheckRedirectUri(): bool
    {
        return in_array($this, [self::DingTalkV2, self::WeChatEnterprise, self::WeChatMp, self::WeChatMiniProgram, self::Alipay], true);
    }

    public function ignoreCheckState(): bool
    {
        return $this === self::WeChatMiniProgram || $this === self::Alipay;
    }
}
