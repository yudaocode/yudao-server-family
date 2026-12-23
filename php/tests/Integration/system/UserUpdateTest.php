<?php

declare(strict_types=1);

namespace tests\Integration\system;

use app\framework\common\exception\ServiceException;
use app\framework\datapermission\DataPermissionScope;
use app\framework\db\Db;
use app\framework\operatelog\OperateLogRequest;
use app\framework\tenant\TenantScope;
use app\framework\web\binding\LongList;
use app\system\enums\ErrorCode;
use app\system\user\AdminUserManageService;
use app\system\user\UserSaveReqVO;
use tests\Integration\IntegrationTestCase;

final class UserUpdateTest extends IntegrationTestCase
{
    /**
     * AdminUserServiceImpl#updateUser 不带编号：账号已占用先报已存在；昵称或头像不为 null（空串也算）按系统异常，岗位一起回滚；
     * 只带岗位时成功，每次都插入 user_id 为 0 的行；都没有时成功，没有效果。用户行始终不变。
     */
    public function testUpdateWithoutId(): void
    {
        $suffix = self::suffix();
        $tenant = self::createTenant('it-user-' . $suffix);
        $scope = TenantScope::of($tenant);
        self::createUser($tenant, 'ituser' . $suffix, 'pass1234');
        $posts = array_map(static fn(int $i): int => Db::insert(self::conn(), 'system_post', [
            'name' => $suffix . $i, 'code' => $suffix . $i, 'sort' => $i, 'status' => 0, 'tenant_id' => $tenant,
        ]), [1, 2]);
        $users = static fn(): array => Db::table(self::conn(), 'system_users')->where('tenant_id', '=', $tenant)->order('id')->select()->toArray();
        $before = $users();
        $userPosts = static function () use ($tenant): array {
            $rows = Db::table(self::conn(), 'system_user_post')->where('tenant_id', '=', $tenant)
                ->field('user_id,post_id,creator')->order('post_id')->order('id')->select()->toArray();

            return array_map(static fn(array $row): array => [(int) $row['user_id'], (int) $row['post_id'], (string) $row['creator']], $rows);
        };
        $update = static fn(string $username, ?string $nickname, ?string $avatar, LongList $postIds = new LongList([])) => self::make(AdminUserManageService::class)->updateUser(
            new OperateLogRequest(1, 2, 'PUT', '/admin-api/system/user/update', '127.0.0.1', 'it'),
            $scope,
            DataPermissionScope::ignore('测试'),
            new UserSaveReqVO(null, $username, $nickname, null, null, $postIds, null, null, null, $avatar, 'pass1234'),
        );

        $free = 'itfree' . $suffix;
        try {
            $update('ituser' . $suffix, null, null, new LongList($posts));
            self::fail('账号已占用时应报错');
        } catch (ServiceException $e) {
            self::assertSame(ErrorCode::userUsernameExists()->code, $e->errorCode);
        }
        $update($free, null, null);
        self::assertSame([], $userPosts());

        $inserted = [];
        for ($i = 1; $i <= 2; $i++) {
            $update($free, null, null, new LongList(array_reverse($posts)));
            $inserted = array_merge(array_fill(0, $i, [0, $posts[0], '1']), array_fill(0, $i, [0, $posts[1], '1']));
            self::assertSame($inserted, $userPosts(), '第 ' . $i . ' 次');
        }
        $avatar = 'https://example.com/a.png';
        foreach ([['昵称', null], ['', null], [null, $avatar]] as [$nickname, $image]) {
            foreach ([[], $posts] as $postIds) {
                try {
                    $update($free, $nickname, $image, new LongList($postIds));
                    self::fail('应按系统异常');
                } catch (\RuntimeException $e) {
                    self::assertNotInstanceOf(ServiceException::class, $e);
                    self::assertSame('修改用户没有编号', $e->getMessage());
                }
                self::assertSame($inserted, $userPosts(), '岗位应当回滚');
            }
        }
        self::assertSame($before, $users());
    }
}
