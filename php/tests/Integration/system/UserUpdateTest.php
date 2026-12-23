<?php

declare(strict_types=1);

namespace tests\Integration\system;

use app\framework\common\exception\ServiceException;
use app\framework\datapermission\DataPermissionScope;
use app\framework\db\Db;
use app\framework\operatelog\OperateLogRequest;
use app\framework\tenant\TenantScope;
use app\system\enums\ErrorCode;
use app\system\user\AdminUserManageService;
use app\system\user\UserSaveReqVO;
use tests\Integration\IntegrationTestCase;

final class UserUpdateTest extends IntegrationTestCase
{
    /** AdminUserServiceImpl#updateUser 不带编号：账号已占用先报已存在，昵称或头像不为 null 按系统异常，都没有时成功，都不写库。 */
    public function testUpdateWithoutId(): void
    {
        $suffix = self::suffix();
        $tenant = self::createTenant('it-user-' . $suffix);
        $scope = TenantScope::of($tenant);
        self::createUser($tenant, 'ituser' . $suffix, 'pass1234');
        $users = static fn(): array => Db::table(self::conn(), 'system_users')->where('tenant_id', '=', $tenant)->order('id')->select()->toArray();
        $before = $users();
        $update = static fn(string $username, ?string $nickname, ?string $avatar) => self::make(AdminUserManageService::class)->updateUser(
            new OperateLogRequest(1, 2, 'PUT', '/admin-api/system/user/update', '127.0.0.1', 'it'),
            $scope,
            DataPermissionScope::ignore('测试'),
            new UserSaveReqVO(null, $username, $nickname, null, null, null, null, null, null, $avatar, 'pass1234'),
        );

        try {
            $update('ituser' . $suffix, '昵称', null);
            self::fail('账号已占用时应报错');
        } catch (ServiceException $e) {
            self::assertSame(ErrorCode::userUsernameExists()->code, $e->errorCode);
        }
        foreach ([['昵称', null], [null, 'https://example.com/a.png']] as [$nickname, $avatar]) {
            try {
                $update('itfree' . $suffix, $nickname, $avatar);
                self::fail('应按系统异常');
            } catch (\RuntimeException $e) {
                self::assertNotInstanceOf(ServiceException::class, $e);
                self::assertSame('修改用户没有编号', $e->getMessage());
            }
        }
        $update('itfree' . $suffix, null, null);
        self::assertSame($before, $users());
    }
}
