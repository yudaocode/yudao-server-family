<?php

declare(strict_types=1);

namespace tests\Integration\system;

use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use app\system\auth\AuthService;
use app\system\auth\LoginClient;
use app\system\oauth2\OAuth2TokenService;
use tests\Integration\IntegrationTestCase;

final class AuthLogoutTest extends IntegrationTestCase
{
    /** 用户已删除时照常登出：令牌失效，登出日志的用户名为空串。 */
    public function testLogoutAfterUserIsDeleted(): void
    {
        $suffix = self::suffix();
        $tenant = self::createTenant('it-logout-' . $suffix);
        $user = self::createUser($tenant, 'itlogout' . $suffix, 'pass1234');
        $scope = TenantScope::of($tenant);
        $token = self::make(OAuth2TokenService::class)->createAccessToken($scope, $user, 2, 'default', null)->accessToken;
        Db::table(self::conn(), 'system_users')->where('id', '=', $user)->delete();

        self::make(AuthService::class)->logout($scope, new LoginClient('127.0.0.1', 'it', null), $token);

        self::assertFalse(self::redis()->get('oauth2_access_token:' . $token));
        $logs = Db::table(self::conn(), 'system_login_log')->where('user_id', '=', $user)->field('log_type, username')->select()->toArray();
        self::assertEquals([['log_type' => 200, 'username' => '']], $logs);
    }
}
