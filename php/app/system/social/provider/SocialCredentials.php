<?php

declare(strict_types=1);

namespace app\system\social\provider;

/**
 * 社交客户端的凭据（system_social_client 的 client_id、client_secret、agent_id、public_key）。含密钥，不要写进日志。
 */
final readonly class SocialCredentials
{
    public function __construct(
        public string $clientId,
        public string $clientSecret,
        public string $agentId = '',
        public string $publicKey = '',
    ) {}

    /**
     * Java buildAuthRequest 的配置完整性：客户端编号、密钥非空白；企业微信还要 agentId，支付宝还要公钥。
     */
    public function complete(SocialSource $source): bool
    {
        $ok = !self::isBlank($this->clientId) && !self::isBlank($this->clientSecret);
        if ($source === SocialSource::WeChatEnterprise) {
            $ok = $ok && !self::isBlank($this->agentId);
        }
        if ($source === SocialSource::Alipay) {
            $ok = $ok && !self::isBlank($this->publicKey);
        }

        return $ok;
    }

    /**
     * 同 Go strings.TrimSpace（unicode.IsSpace）后为空。
     */
    public static function isBlank(string $value): bool
    {
        $space = '[\t\n\v\f\r \x{85}\x{A0}\x{1680}\x{2000}-\x{200A}\x{2028}\x{2029}\x{202F}\x{205F}\x{3000}]';

        return preg_match('/^' . $space . '*$/Du', $value) === 1;
    }
}
