<?php

declare(strict_types=1);

namespace tests\Integration\framework;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\infra\codegen\meta\DatabaseTableReader;
use app\infra\codegen\meta\DbField;
use app\infra\codegen\meta\DbTableInfo;
use app\infra\datasource\DataSourceConfigDO;
use app\infra\datasource\JdbcConnection;
use tests\Integration\IntegrationTestCase;
use think\db\exception\PDOException;
use think\db\PDOConnection;

/** 只在 SQL Server 上运行：行锁表提示、OFFSET FETCH 分页、数值与二进制读写、分批删除、读表结构。 */
final class SqlServerTest extends IntegrationTestCase
{
    private PDOConnection $conn;

    private string $table;

    protected function setUp(): void
    {
        if (!self::isSqlServer()) {
            self::markTestSkipped('只在 SQL Server 运行');
        }
        $this->conn = self::newConnection();
        $this->table = 'it_mssql_' . self::suffix();
        $this->conn->execute("CREATE TABLE {$this->table} (id bigint IDENTITY(1,1) PRIMARY KEY, name nvarchar(50) NOT NULL, price decimal(10,2), "
            . 'content varbinary(max), create_time datetime2, creator nvarchar(64), updater nvarchar(64))');
        $this->conn->execute("EXEC sp_addextendedproperty 'MS_Description', N'测试表', 'SCHEMA', 'dbo', 'TABLE', '{$this->table}'");
        $this->conn->execute("EXEC sp_addextendedproperty 'MS_Description', N'名称', 'SCHEMA', 'dbo', 'TABLE', '{$this->table}', 'COLUMN', 'name'");
        foreach (['一', '二', '三', '四', '五'] as $day => $name) {
            Db::insert($this->conn, $this->table, ['name' => $name, 'create_time' => '2026-01-0' . ($day + 1) . ' 00:00:00']);
        }
    }

    protected function tearDown(): void
    {
        if (isset($this->table)) {
            $this->conn->execute("DROP TABLE {$this->table}");
            $this->conn->close();
        }
    }

    public function testRowLocks(): void
    {
        $other = self::newConnection();
        $other->connect()->exec('SET LOCK_TIMEOUT 200'); // 经预处理执行时返回后即失效
        $read = fn(PDOConnection $conn, int $id, bool|string $lock): array => Db::table($conn, $this->table)->where('id', '=', $id)->order('id')->limit(1)
            ->lock($lock)->field('id, name')->select()->toArray();
        $blocked = static function (\Closure $action): void {
            try {
                $action();
                self::fail('应当等锁超时');
            } catch (PDOException $e) {
                self::assertStringContainsString('1222', $e->getMessage() . json_encode($e->getData()));
            }
        };
        $shared = Db::sharedLock($this->conn);
        try {
            $this->conn->startTrans();
            self::assertSame('一', $read($this->conn, 1, true)[0]['name']);
            $blocked(static fn(): array => $read($other, 1, true));
            $blocked(static fn(): array => $read($other, 1, $shared));
            self::assertSame('二', $read($other, 2, true)[0]['name'], '只锁命中的行');
            $this->conn->rollback();

            $this->conn->startTrans();
            $read($this->conn, 1, $shared);
            self::assertCount(1, $read($other, 1, $shared), '共享锁相容');
            $blocked(static fn(): array => $read($other, 1, true));
            $blocked(fn(): int => (int) Db::table($other, $this->table)->where('id', '=', 1)->update(['name' => '改']));
            $this->conn->rollback();
        } finally {
            $other->close();
        }
    }

    public function testPagingAndLimits(): void
    {
        $names = fn(int $page): array => Db::table($this->conn, $this->table)->order('id', 'desc')->page($page, 2)->column('name');
        self::assertSame([['五', '四'], ['三', '二'], ['一']], [$names(1), $names(2), $names(3)]);
        self::assertCount(2, Db::table($this->conn, $this->table)->limit(2)->select(), '没有排序也能限制行数');
        self::assertSame(5, Db::table($this->conn, $this->table)->count());

        // UPDATE、DELETE 带 limit 报语法错误，不会改到更多行
        try {
            Db::table($this->conn, $this->table)->where('id', '>', 0)->limit(1)->delete();
            self::fail('应当报语法错误');
        } catch (PDOException) {
        }
        self::assertSame(5, Db::table($this->conn, $this->table)->count());

        $now = new \DateTimeImmutable('2026-01-05 12:00:00', new \DateTimeZone('Asia/Shanghai'));
        self::assertSame(4, Db::cleanBefore($this->conn, $this->table, 'create_time', $now, 1, 2), '分批删完');
        self::assertSame(['五'], Db::table($this->conn, $this->table)->column('name'));
    }

    public function testValues(): void
    {
        $bytes = random_bytes(3000) . "\0\xff";
        $id = Db::insert($this->conn, $this->table, ['name' => "'中文😀", 'price' => '0.50', 'content' => Db::binary($this->conn, $bytes)]);
        $row = Db::table($this->conn, $this->table)->where('id', '=', $id)->find();
        self::assertIsArray($row);
        self::assertSame([$id, "'中文😀", '0.50'], [$row['id'], $row['name'], $row['price']]);
        self::assertSame($bytes, Db::readBinary($row['content']));
        self::assertSame($id, Db::table($this->conn, $this->table)->where('id', '=', $id)->value('id'));
    }

    public function testReadsTableMetadata(): void
    {
        $url = (string) getenv('YUDAO_TEST_DATABASE_URL');
        $master = DataSourceConfigDO::master($url);
        self::assertNotNull($master);
        $password = self::make(YudaoConfig::class)->database['password'];
        self::assertTrue(JdbcConnection::isConnectionOK($master->url, $master->username, $password));
        self::assertFalse(JdbcConnection::isConnectionOK($master->url, $master->username, $password . 'x'));

        $pdo = JdbcConnection::open($master->url, $master->username, $password);
        $external = static function (string $sql, array $binds) use ($pdo): array {
            $statement = $pdo->prepare($sql);
            $statement->execute($binds);

            return array_values($statement->fetchAll(\PDO::FETCH_ASSOC));
        };
        $own = fn(string $sql, array $binds): array => array_values($this->conn->query($sql, $binds));
        foreach ([$external, $own] as $query) {
            $reader = new DatabaseTableReader($query, 'sqlsrv');
            self::assertContains($this->table, array_map(static fn(DbTableInfo $table): string => $table->name, $reader->listTables()));
            $table = $reader->getTable(strtoupper($this->table));
            self::assertNotNull($table);
            self::assertSame(['测试表', true], [$table->comment, $table->havePrimaryKey]);
            self::assertSame([
                ['id', 'BIGINT', 'Long', false, true, ''],
                ['name', 'NVARCHAR', 'String', false, false, '名称'],
                ['price', 'DECIMAL', 'BigDecimal', true, false, ''],
                ['content', 'VARBINARY', 'byte[]', true, false, ''],
                ['create_time', 'TIMESTAMP', 'LocalDateTime', true, false, ''],
            ], array_map(
                static fn(DbField $f): array => [$f->name, $f->jdbcType, $f->javaType, $f->nullable, $f->keyFlag, $f->comment],
                array_slice($table->fields, 0, 5),
            ));
        }
    }
}
