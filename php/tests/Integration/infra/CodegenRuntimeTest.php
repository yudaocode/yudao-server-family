<?php

declare(strict_types=1);

namespace tests\Integration\infra;

use app\framework\common\exception\ServiceException;
use app\framework\db\Db;
use app\framework\db\enums\DbType;
use app\framework\tenant\TenantScope;
use app\infra\codegen\CodegenColumnDO;
use app\infra\codegen\CodegenCreateListReqVO;
use app\infra\codegen\CodegenService;
use app\infra\codegen\CodegenTableDO;
use app\infra\enums\CodegenTemplateType;
use tests\Integration\IntegrationTestCase;
use think\db\PDOConnection;

/**
 * 生成的 PHP 后端代码在真库上执行：现场建表，经导入、生成得到代码，加载后调用生成的 Service。
 */
final class CodegenRuntimeTest extends IntegrationTestCase
{
    private const string MODULE = 'itgen';

    /** @var list<string> */
    private array $tables = [];

    /** @var list<int> */
    private array $imported = [];

    protected function setUp(): void
    {
        if (!in_array(self::pdo()->getConfig('type'), [DbType::MY_SQL, DbType::POSTGRE_SQL], true)) {
            self::markTestSkipped('建表语句只有 MySQL、PostgreSQL 两份');
        }
    }

    protected function tearDown(): void
    {
        foreach ($this->imported as $id) {
            Db::table(self::conn(), CodegenColumnDO::TABLE)->where('table_id', '=', $id)->delete();
            Db::table(self::conn(), CodegenTableDO::TABLE)->where('id', '=', $id)->delete();
        }
        foreach ($this->tables as $table) {
            self::pdo()->execute('DROP TABLE IF EXISTS ' . $table);
            if (self::isPostgres()) {
                self::pdo()->execute('DROP SEQUENCE IF EXISTS ' . $table . '_seq');
            }
        }
    }

    /** 树表：父编号为 null 时同级重名的条件是 `parent_id = NULL`，不命中；多于一行重名按系统异常。 */
    public function testTree(): void
    {
        $suffix = self::suffix();
        $class = 'ItTree' . $suffix;
        $table = $this->createTable('tree_' . $suffix, '生成树表', ['parent_id' => ['bigint NULL', '父编号'], 'name' => ['varchar(30) NOT NULL', '名字']]);
        [$id, $columns] = $this->import($table, $class, 'tree' . $suffix);
        $this->configure($id, [
            'template_type' => CodegenTemplateType::TREE, 'tree_parent_column_id' => $columns['parent_id'], 'tree_name_column_id' => $columns['name'],
        ]);
        $service = $this->load($id, 'tree' . $suffix, $class);
        $tenant = TenantScope::of(1);
        $bind = static fn(?int $rowId, ?int $parentId, string $name): object => self::bind(
            self::generated('tree' . $suffix, $class . 'SaveReqVO'),
            ['id' => $rowId, 'parentId' => $parentId, 'name' => $name],
        );
        $create = static function (?int $parentId, string $name) use ($service, $class, $tenant, $bind): int {
            $id = self::call($service, 'create' . $class, $tenant, 1, $bind(null, $parentId, $name));
            self::assertIsInt($id);

            return $id;
        };
        $update = static fn(int $rowId, ?int $parentId, string $name): mixed => self::call($service, 'update' . $class, $tenant, 1, $bind($rowId, $parentId, $name));

        $first = $create(null, 'a');
        $second = $create(null, 'a');
        self::assertNotSame($first, $second);
        $update($second, null, 'a');

        $root = $create(0, 'a');
        self::assertStringContainsString('已经存在该名字', self::businessError(static fn() => $create(0, 'a')));
        $update($root, 0, 'a');
        $child = $create($root, 'a');
        self::assertStringContainsString('不能设置自己的子', self::businessError(static fn() => $update($root, $child, 'a')));
        self::assertStringContainsString('无法删除', self::businessError(fn() => self::call($service, 'delete' . $class, $tenant, 1, $root)));

        Db::table(self::conn(), $table)->where('id', '=', $first)->update(['parent_id' => 0]);
        self::assertSystemError(static fn() => $create(0, 'a'));

        self::call($service, 'delete' . $class, $tenant, 1, $child);
        self::call($service, 'delete' . $class, $tenant, 1, $root);
        self::assertSame([$first, $second], array_map(intval(...), Db::notDeleted(Db::table(self::conn(), $table), $table)->order('id')->column('id')));
    }

    /** 普通主子表：按编号对比子表（改、增、删）；null 成员查过主表后按系统异常，整个修改回滚；删除主表带走子表。 */
    public function testMasterAndSub(): void
    {
        $suffix = self::suffix();
        $class = 'ItMaster' . $suffix;
        $business = 'master' . $suffix;
        $master = $this->createTable('master_' . $suffix, '生成主表', ['name' => ['varchar(30) NOT NULL', '名字']]);
        $sub = $this->createTable('sub_' . $suffix, '生成子表', ['master_id' => ['bigint NOT NULL', '主表编号'], 'name' => ['varchar(30) NOT NULL', '名字']]);
        [$masterTableId] = $this->import($master, $class, $business);
        [$subTableId, $columns] = $this->import($sub, 'ItSub' . $suffix, 'sub' . $suffix);
        $this->configure($masterTableId, ['template_type' => CodegenTemplateType::MASTER_NORMAL]);
        $this->configure($subTableId, [
            'template_type' => CodegenTemplateType::SUB, 'master_table_id' => $masterTableId,
            'sub_join_column_id' => $columns['master_id'], 'sub_join_many' => 1,
        ]);
        $service = $this->load($masterTableId, $business, $class);
        $tenant = TenantScope::of(1);
        $bind = static fn(array $data, array $subs): object => self::bind(
            self::generated($business, $class . 'SaveReqVO'),
            $data + ['itSub' . $suffix . 's' => array_map(static fn(?array $row): ?object => $row === null ? null : (object) $row, $subs)],
        );
        $names = static fn(int $id): array => Db::notDeleted(Db::table(self::conn(), $sub), $sub)->where('master_id', '=', $id)->order('id')->column('name', 'id');
        $masterName = static fn(int $id): mixed => Db::table(self::conn(), $master)->where('id', '=', $id)->value('name');

        $id = self::call($service, 'create' . $class, $tenant, 1, $bind(['name' => 'm1'], [['name' => 'x'], ['name' => 'y']]));
        self::assertIsInt($id);
        $rows = $names($id);
        self::assertSame(['x', 'y'], array_values($rows));
        $kept = (int) array_key_first($rows);

        self::call($service, 'update' . $class, $tenant, 1, $bind(['id' => $id, 'name' => 'm2'], [['id' => $kept, 'name' => 'x2'], ['name' => 'z']]));
        $rows = $names($id);
        self::assertSame(['x2', 'z'], array_values($rows));
        self::assertSame($kept, (int) array_key_first($rows));

        self::assertSystemError(static fn() => self::call($service, 'update' . $class, $tenant, 1, $bind(['id' => $id, 'name' => 'm3'], [['name' => 'n'], null])));
        self::assertSame('m2', $masterName($id));
        self::assertSame($rows, $names($id));
        self::assertStringContainsString('不存在', self::businessError(
            static fn() => self::call($service, 'update' . $class, $tenant, 1, $bind(['id' => $id + 1, 'name' => 'm3'], [null])),
        ));

        self::call($service, 'delete' . $class, $tenant, 1, $id);
        self::assertSame([], $names($id));
        self::assertNull(self::call($service, 'get' . $class, $tenant, $id));
    }

    /**
     * 建带审计列与租户列的表，返回表名。
     *
     * @param array<string, array{0: string, 1: string}> $columns 列名 → [类型, 注释]
     */
    private function createTable(string $name, string $comment, array $columns): string
    {
        $table = self::MODULE . '_' . $name;
        $postgres = self::isPostgres();
        $columns = ['id' => [$postgres ? 'bigint NOT NULL PRIMARY KEY' : 'bigint NOT NULL AUTO_INCREMENT PRIMARY KEY', '编号']] + $columns + [
            'creator' => ["varchar(64) NULL DEFAULT ''", '创建者'],
            'create_time' => [$postgres ? 'timestamp NOT NULL' : 'datetime NOT NULL', '创建时间'],
            'updater' => ["varchar(64) NULL DEFAULT ''", '更新者'],
            'update_time' => [$postgres ? 'timestamp NOT NULL' : 'datetime NOT NULL', '更新时间'],
            'deleted' => [$postgres ? 'int2 NOT NULL DEFAULT 0' : "bit(1) NOT NULL DEFAULT b'0'", '是否删除'],
            'tenant_id' => ['bigint NOT NULL DEFAULT 0', '租户编号'],
        ];
        $lines = [];
        foreach ($columns as $column => [$type, $text]) {
            $lines[] = $column . ' ' . $type . ($postgres ? '' : " COMMENT '" . $text . "'");
        }
        $this->tables[] = $table;
        self::pdo()->execute('CREATE TABLE ' . $table . ' (' . implode(', ', $lines) . ')' . ($postgres ? '' : " COMMENT = '" . $comment . "'"));
        if ($postgres) {
            self::pdo()->execute('CREATE SEQUENCE ' . $table . '_seq');
            self::pdo()->execute('COMMENT ON TABLE ' . $table . " IS '" . $comment . "'");
            foreach ($columns as $column => [, $text]) {
                self::pdo()->execute('COMMENT ON COLUMN ' . $table . '.' . $column . " IS '" . $text . "'");
            }
        }

        return $table;
    }

    /**
     * 导入表并设定类名与业务名。
     *
     * @return array{0: int, 1: array<string, int>} 表定义编号，列名 → 字段编号
     */
    private function import(string $table, string $class, string $business): array
    {
        $service = self::make(CodegenService::class);
        [$id] = $service->createCodegenList(1, 'it', new CodegenCreateListReqVO(0, [$table]));
        $this->imported[] = $id;
        $this->configure($id, ['class_name' => $class, 'business_name' => $business]);
        $columns = [];
        foreach ($service->getCodegenColumnList($id) as $column) {
            $columns[$column->columnName] = $column->id;
        }

        return [$id, $columns];
    }

    /**
     * @param array<string, int|string> $values
     */
    private function configure(int $id, array $values): void
    {
        Db::table(self::conn(), CodegenTableDO::TABLE)->where('id', '=', $id)->update($values);
    }

    /** 生成代码并加载（控制器与路由除外），返回生成的 Service。 */
    private function load(int $id, string $business, string $class): object
    {
        foreach (self::make(CodegenService::class)->generationCodes($id) as [$path, $code]) {
            if (!str_ends_with($path, '.php') || str_ends_with($path, 'Controller.php') || str_ends_with($path, 'Routes.php')) {
                continue;
            }
            $file = (string) tempnam(sys_get_temp_dir(), 'codegen');
            file_put_contents($file, $code);
            require $file;
            unlink($file);
        }

        return self::make(self::generated($business, $class . 'Service'));
    }

    /**
     * @return class-string
     */
    private static function generated(string $business, string $class): string
    {
        $name = 'app\\' . self::MODULE . '\\' . $business . '\\' . $class;
        self::assertTrue(class_exists($name), $name);

        return $name;
    }

    /**
     * @param array<string, mixed> $data
     */
    private static function bind(string $class, array $data): object
    {
        $bind = [$class, 'fromJson'];
        self::assertIsCallable($bind);
        $req = $bind((object) $data);
        self::assertIsObject($req);

        return $req;
    }

    private static function call(object $target, string $method, mixed ...$args): mixed
    {
        $callable = [$target, $method];
        self::assertIsCallable($callable);

        return $callable(...$args);
    }

    /**
     * @param \Closure(): mixed $run
     */
    private static function businessError(\Closure $run): string
    {
        try {
            $run();
        } catch (ServiceException $e) {
            return $e->errorMsg;
        }
        self::fail('应抛出业务异常');
    }

    /**
     * @param \Closure(): mixed $run
     */
    private static function assertSystemError(\Closure $run): void
    {
        try {
            $run();
        } catch (\RuntimeException $e) {
            self::assertNotInstanceOf(ServiceException::class, $e, $e->getMessage());

            return;
        }
        self::fail('应抛出系统异常');
    }

    private static function pdo(): PDOConnection
    {
        $conn = self::conn();
        self::assertInstanceOf(PDOConnection::class, $conn);

        return $conn;
    }
}
