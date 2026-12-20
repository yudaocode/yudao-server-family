<?php

declare(strict_types=1);

namespace tests\Integration\system;

use app\framework\common\exception\ServiceException;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use app\system\oauth2\OAuth2TokenService;
use tests\Integration\IntegrationTestCase;
use think\db\Raw;

/**
 * 令牌的签发、缓存、刷新与撤销（真库 + 真 Redis）：缓存按 Java 格式写入，撤销时删除；刷新、撤销只在令牌所属租户内。
 */
final class OAuth2TokenServiceTest extends IntegrationTestCase
{
    public function testCreateCacheRefreshRemove(): void
    {
        $suffix = self::suffix();
        $tenant = self::createTenant('it-token-' . $suffix);
        $other = self::createTenant('it-token-other-' . $suffix);
        $user = self::createUser($tenant, 'ittoken' . $suffix, 'pass1234');
        $tokens = self::make(OAuth2TokenService::class);
        $scope = TenantScope::of($tenant);

        $created = $tokens->createAccessToken($scope, $user, 2, 'default', null);
        self::assertMatchesRegularExpression('/^[0-9a-f]{32}\z/', $created->accessToken);
        $cached = self::redis()->get('oauth2_access_token:' . $created->accessToken);
        self::assertIsString($cached);
        $json = json_decode($cached, true, 512, JSON_THROW_ON_ERROR);
        self::assertIsArray($json);
        self::assertSame([$created->accessToken, $created->refreshToken, $user, 2, $tenant], [
            $json['accessToken'], $json['refreshToken'], $json['userId'], $json['userType'], $json['tenantId'],
        ]);
        self::assertGreaterThan(0, self::redis()->ttl('oauth2_access_token:' . $created->accessToken));

        $login = $tokens->checkAccessToken($created->accessToken);
        self::assertSame([$user, $tenant], [$login->id, $login->tenantId]);

        // 别的租户刷新：无效的刷新令牌
        try {
            $tokens->refreshAccessToken(TenantScope::of($other), $created->refreshToken, 'default', null);
            self::fail('应当拒绝');
        } catch (ServiceException $e) {
            self::assertSame([400, '无效的刷新令牌'], [$e->errorCode, $e->errorMsg]);
        }
        $refreshed = $tokens->refreshAccessToken($scope, $created->refreshToken, 'default', null);
        self::assertSame($created->refreshToken, $refreshed->refreshToken);
        self::assertNotSame($created->accessToken, $refreshed->accessToken);

        // 别的租户撤销：忽略
        self::assertNull($tokens->removeAccessToken(TenantScope::of($other), $created->accessToken, null));
        self::assertNotFalse(self::redis()->get('oauth2_access_token:' . $created->accessToken));

        $removed = $tokens->removeAccessToken($scope, $created->accessToken, null);
        self::assertSame($created->accessToken, $removed?->accessToken);
        foreach ([$created->accessToken, $refreshed->accessToken] as $token) {
            self::assertFalse(self::redis()->get('oauth2_access_token:' . $token));
            try {
                $tokens->checkAccessToken($token);
                self::fail('应当失效');
            } catch (ServiceException $e) {
                self::assertSame(401, $e->errorCode);
            }
        }
        $row = Db::table(self::conn(), 'system_oauth2_refresh_token')->where('refresh_token', '=', $created->refreshToken)
            ->field(new Raw(self::deletedAsInt() . ' AS d'))->find();
        self::assertSame(['d' => 1], $row);
    }

    public function testExpiredAccessTokenRejected(): void
    {
        $suffix = self::suffix();
        $tenant = self::createTenant('it-expired-' . $suffix);
        $user = self::createUser($tenant, 'itexpired' . $suffix, 'pass1234');
        $tokens = self::make(OAuth2TokenService::class);
        $created = $tokens->createAccessToken(TenantScope::of($tenant), $user, 2, 'default', null);
        Db::table(self::conn(), 'system_oauth2_access_token')->where('access_token', '=', $created->accessToken)
            ->update(['expires_time' => '2020-01-01 00:00:00']);
        self::redis()->del('oauth2_access_token:' . $created->accessToken);

        try {
            $tokens->checkAccessToken($created->accessToken);
            self::fail('应当过期');
        } catch (ServiceException $e) {
            self::assertSame([401, '访问令牌已过期'], [$e->errorCode, $e->errorMsg]);
        }
    }
}
