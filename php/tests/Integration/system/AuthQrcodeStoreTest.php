<?php

declare(strict_types=1);

namespace tests\Integration\system;

use app\framework\common\exception\ServiceException;
use app\framework\tenant\TenantScope;
use app\system\auth\AuthQrcodeStore;
use app\system\enums\AuthQrcodeStatus;
use tests\Integration\IntegrationTestCase;

/**
 * 扫码登录的三段 Lua（真 Redis）：创建不覆盖、确认绑定一次、领取校验摘要并只领一次、键带租户。
 */
final class AuthQrcodeStoreTest extends IntegrationTestCase
{
    public function testCreateConfirmPollOnce(): void
    {
        $store = self::make(AuthQrcodeStore::class);
        $scope = TenantScope::of(91_000_000 + random_int(1, 999_999));
        $id = bin2hex(random_bytes(16));
        $hash = hash('sha256', 'secret');
        $key = AuthQrcodeStore::key($scope, $id);
        self::assertSame('auth_qrcode:' . $id . ':' . $scope->id(), $key);

        $store->create($scope, $id, $hash);
        self::assertSame(['status' => '0', 'secretHash' => $hash], self::redis()->hGetAll($key));
        $ttl = self::redis()->ttl($key);
        self::assertTrue($ttl > 0 && $ttl <= AuthQrcodeStore::EXPIRE_SECONDS);
        self::assertErrorCode(1_002_000_009, static fn() => $store->create($scope, $id, $hash));

        self::assertSame([AuthQrcodeStatus::WAITING, null], $store->poll($scope, $id, $hash));
        self::assertErrorCode(1_002_000_009, static fn() => $store->poll($scope, $id, hash('sha256', 'other')));
        self::assertErrorCode(1_002_000_009, static fn() => $store->poll(TenantScope::of((int) $scope->id() + 1), $id, $hash));

        $store->confirm($scope, $id, 7);
        $store->confirm($scope, $id, 7);
        self::assertErrorCode(1_002_000_010, static fn() => $store->confirm($scope, $id, 8));
        self::assertSame('7', self::redis()->hGet($key, 'userId'));

        self::assertSame([AuthQrcodeStatus::CONFIRMED, 7], $store->poll($scope, $id, $hash));
        self::assertSame(0, self::redis()->exists($key));
        self::assertErrorCode(1_002_000_009, static fn() => $store->poll($scope, $id, $hash));
        self::assertErrorCode(1_002_000_009, static fn() => $store->confirm($scope, $id, 7));
    }

    private static function assertErrorCode(int $code, \Closure $action): void
    {
        try {
            $action();
            self::fail('应报 ' . $code);
        } catch (ServiceException $e) {
            self::assertSame($code, $e->errorCode);
        }
    }
}
