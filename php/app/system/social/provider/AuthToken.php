<?php

declare(strict_types=1);

namespace app\system\social\provider;

/**
 * JustAuth AuthToken。序列化与 Jackson 一致：字段按声明顺序，null 也输出。含令牌，不要写进日志。
 */
final class AuthToken
{
    public ?string $accessToken = null;
    public int $expireIn = 0;
    public ?string $refreshToken = null;
    public int $refreshTokenExpireIn = 0;
    public ?string $uid = null;
    public ?string $openId = null;
    public ?string $accessCode = null;
    public ?string $unionId = null;
    public ?string $scope = null;
    public ?string $tokenType = null;
    public ?string $idToken = null;
    public ?string $macAlgorithm = null;
    public ?string $macKey = null;
    public ?string $code = null;
    public bool $snapshotUser = false;
    public ?string $oauthToken = null;
    public ?string $oauthTokenSecret = null;
    public ?string $userId = null;
    public ?string $screenName = null;
    public ?bool $oauthCallbackConfirmed = null;
    public ?string $username = null;
    public ?string $corpId = null;

    /**
     * 字段名与值，按声明顺序。
     *
     * @return array<string, string|int|bool|null>
     */
    public function fields(): array
    {
        return get_object_vars($this);
    }

    /**
     * 保存用的令牌 JSON（raw_token_info）：访问令牌、刷新令牌、idToken、accessCode、code、oauthToken(Secret)、macKey 置为
     * null，超过列宽存 {"truncated":true}。不修改本对象。
     */
    public function rawTokenJson(): string
    {
        $fields = $this->fields();
        foreach (['accessToken', 'refreshToken', 'idToken', 'accessCode', 'code', 'oauthToken', 'oauthTokenSecret', 'macKey'] as $key) {
            $fields[$key] = null;
        }
        $parts = [];
        foreach ($fields as $key => $value) {
            $parts[] = SocialJson::encode($key) . ':' . SocialJson::encode($value);
        }

        return SocialSanitize::fitColumn('{' . implode(',', $parts) . '}');
    }
}
