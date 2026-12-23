<?php

declare(strict_types=1);

namespace tests\Integration\system;

use app\framework\common\exception\ServiceException;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use app\infra\job\JobRepository;
use app\infra\job\JobSaveReqVO;
use app\infra\job\JobService;
use app\system\dict\DictRepository;
use app\system\oauth2\OAuth2ClientService;
use app\system\permission\grant\PermissionRepository;
use app\system\post\PostRepository;
use tests\Integration\IntegrationTestCase;

/** 库里已有重名数据时，查重与按编码取数同 Java selectOne：一行照常返回，两行按系统异常。 */
final class SelectOneTest extends IntegrationTestCase
{
    /** @var array<string, list<int>> 表名 → 本用例插入的行 */
    private array $rows = [];

    protected function tearDown(): void
    {
        foreach ($this->rows as $table => $ids) {
            Db::table(self::conn(), $table)->whereIn('id', $ids)->delete();
        }
    }

    public function testTwoRowsAreSystemException(): void
    {
        $name = 'it' . self::suffix();
        $scope = TenantScope::of(self::createTenant($name));
        $tenant = ['tenant_id' => $scope->insertId()];
        $dict = self::make(DictRepository::class);
        $posts = self::make(PostRepository::class);
        $permissions = self::make(PermissionRepository::class);
        $clients = self::make(OAuth2ClientService::class);

        $this->check(
            'system_dict_type',
            static fn(int $i): array => ['name' => $name, 'type' => $name . $i, 'status' => 0],
            static fn(): mixed => $dict->selectTypeByName(self::conn(), $name),
        );
        $this->check(
            'system_post',
            static fn(int $i): array => ['name' => $name, 'code' => $name . $i, 'sort' => 1, 'status' => 0] + $tenant,
            static fn(): mixed => $posts->selectByName(self::conn(), $scope, $name),
        );
        $this->check(
            'system_role',
            static fn(int $i): array => ['name' => $name . $i, 'code' => $name, 'sort' => 1, 'status' => 0, 'type' => 2] + $tenant,
            static fn(): mixed => $permissions->selectRoleByColumn(self::conn(), $scope, 'code', $name),
        );
        $this->check(
            'system_menu',
            static fn(int $i): array => ['name' => $name . $i, 'type' => 2, 'component_name' => $name],
            static fn(): mixed => $permissions->selectMenuByComponentName(self::conn(), $name),
        );
        $this->check('system_oauth2_client', static fn(int $i): array => [
            'client_id' => $name, 'secret' => 's', 'name' => $name, 'logo' => 'l', 'status' => 0, 'access_token_validity_seconds' => 60,
            'refresh_token_validity_seconds' => 60, 'redirect_uris' => '[]', 'authorized_grant_types' => '[]',
        ], static fn(): mixed => $clients->validOAuthClient($name));
    }

    public function testCreateJobWithDuplicateHandlerRows(): void
    {
        $handler = 'it' . self::suffix() . 'Job';
        $req = new JobSaveReqVO(null, $handler, $handler, null, '0 0 0 1 1 ?', 0, 0, null);
        $this->check(
            JobRepository::TABLE,
            static fn(int $i): array => ['name' => $handler, 'status' => 2, 'handler_name' => $handler, 'cron_expression' => '0 0 0 1 1 ?'],
            static function () use ($req): int {
                try {
                    self::make(JobService::class)->createJob(1, $req);
                } catch (ServiceException $e) {
                    return $e->getCode();
                }
                self::fail('处理器名重复时不应创建成功');
            },
        );
    }

    /**
     * @param \Closure(int): array<string, mixed> $row
     * @param \Closure(): mixed $select
     */
    private function check(string $table, \Closure $row, \Closure $select): void
    {
        $this->rows[$table][] = Db::insert(self::conn(), $table, $row(1) + ['creator' => '', 'updater' => '']);
        self::assertNotNull($select(), $table);
        $this->rows[$table][] = Db::insert(self::conn(), $table, $row(2) + ['creator' => '', 'updater' => '']);
        try {
            $select();
        } catch (\RuntimeException $e) {
            self::assertNotInstanceOf(ServiceException::class, $e, $table);
            self::assertStringContainsString('多行', $e->getMessage(), $table);

            return;
        }
        self::fail($table . ' 有两行时应按系统异常');
    }
}
