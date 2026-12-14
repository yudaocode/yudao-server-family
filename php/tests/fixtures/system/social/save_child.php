<?php

declare(strict_types=1);

/*
 * SocialUserSaveLockTest 的子进程：用独立的数据库连接执行一次 SocialUserService::saveAuthUser，输出一行 JSON：成功
 * {"id": 社交用户编号}，失败 {"error": 异常类名, "message": 异常消息}。连接配置同集成测试（YUDAO_TEST_DATABASE_URL、YUDAO_TEST_REDIS_URL）。
 *
 * 用法：php save_child.php <租户编号> <平台> <openid> <昵称>
 */

use app\framework\redis\RedisConnection;
use app\framework\tenant\TenantScope;
use app\system\social\provider\AuthToken;
use app\system\social\provider\AuthUser;
use app\system\social\provider\CurlSocialHttp;
use app\system\social\provider\JsonObject;
use app\system\social\provider\RedisSocialStateStore;
use app\system\social\provider\SocialPlatformClient;
use app\system\social\SocialUserService;
use Psr\Log\NullLogger;
use tests\Integration\IntegrationTestCase;

require dirname(__DIR__, 4) . '/vendor/autoload.php';

[, $tenantId, $type, $openid, $nickname] = $argv + [null, '0', '0', '', ''];
$probe = new class ('child') extends IntegrationTestCase {
    public static function service(): SocialUserService
    {
        // 同 app/provider.php 的装配；保存社交用户不发平台请求
        self::container()->instance(SocialPlatformClient::class, new SocialPlatformClient(
            new CurlSocialHttp(),
            new RedisSocialStateStore(self::make(RedisConnection::class)),
            new NullLogger(),
            '',
        ));

        return self::make(SocialUserService::class);
    }
};
try {
    $user = new AuthUser((string) $openid, (string) $nickname, null, new AuthToken(), new JsonObject(['unionId' => (string) $openid]));
    $result = ['id' => $probe::service()->saveAuthUser(TenantScope::of((int) $tenantId), (int) $type, $user)->id];
} catch (Throwable $e) {
    $result = ['error' => $e::class, 'message' => $e->getMessage()];
}
echo json_encode($result, JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR), "\n";
