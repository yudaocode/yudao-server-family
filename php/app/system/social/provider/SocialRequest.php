<?php

declare(strict_types=1);

namespace app\system\social\provider;

/**
 * 一次授权请求（Java buildAuthRequest 得到的 JustAuth AuthRequest）：已绑定平台、凭据与回调地址。含密钥，不要写进日志。
 */
final readonly class SocialRequest
{
    public function __construct(
        private SocialPlatformClient $client,
        public SocialSource $source,
        private SocialCredentials $credentials,
        private string $redirectUri,
    ) {}

    /**
     * 生成授权地址并把 state 写入缓存，binding 为「租户:用户类型:平台:社交客户端编号」。
     *
     * @throws SocialAuthException
     */
    public function authorizeUrl(string $state, string $binding): string
    {
        return $this->client->authorizeUrl($this->source, $this->credentials, $this->redirectUri, $state, $binding);
    }

    /**
     * 授权码登录。AuthUser::$uuid 为空时由 service 报「未获取到用户标识」。
     *
     * @throws SocialAuthException
     */
    public function login(string $code, string $state, string $binding): AuthUser
    {
        return $this->client->login($this->source, $this->credentials, $this->redirectUri, $code, $state, $binding);
    }
}
