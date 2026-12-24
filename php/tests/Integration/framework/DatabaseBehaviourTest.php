<?php

declare(strict_types=1);

namespace tests\Integration\framework;

use app\framework\db\Db;
use app\framework\db\Transactions;
use app\system\permission\grant\PermissionRepository;
use app\system\permission\menu\MenuDO;
use app\system\user\AdminUserService;
use tests\Integration\IntegrationTestCase;
use think\db\PDOConnection;
use think\db\Raw;

/**
 * 第一条纵切要求实测的数据库行为（php/AGENTS.md 第 6、8 节）：bit(1) 读写与零值更新、时间列、事务回滚、
 * 逻辑删除，以及 Java 写入的 `$2a$` 密码与 PHP `$2y$` 的互认。
 */
final class DatabaseBehaviourTest extends IntegrationTestCase
{
    public function testGeneratedPrimaryKeyAndJsonMemberTypes(): void
    {
        $conn = self::conn();
        self::assertInstanceOf(PDOConnection::class, $conn);
        $table = 'it_key_' . self::suffix();
        [$key, $json, $time] = match (true) {
            self::isPostgres() => ['BIGINT', 'TEXT', 'TIMESTAMP'],
            self::isSqlServer() => ['BIGINT IDENTITY(1,1)', 'NVARCHAR(MAX)', 'DATETIME2'],
            default => ['BIGINT AUTO_INCREMENT', 'TEXT', 'TIMESTAMP'],
        };
        // ThinkORM 对未指定 schema 的 PostgreSQL 表从 public 读取字段，临时表不会出现在该目录。
        $conn->execute("CREATE TABLE {$table} (biz_no {$key} PRIMARY KEY, tags {$json}, creator VARCHAR(64), updater VARCHAR(64), "
            . "create_time {$time}, update_time {$time})");
        try {
            if (self::isPostgres()) {
                $conn->execute("CREATE SEQUENCE {$table}_seq");
            }
            $now = new \DateTimeImmutable();
            if (self::isSqlServer()) {
                // 自增列不接受请求给出的编号（错误 544），不写入任何行；0 按没有编号处理
                try {
                    Db::insertRow($conn, $table, ['biz_no' => 42, 'tags' => '[1]'], 7, $now, 'biz_no');
                    self::fail('写自增列应当失败');
                } catch (\think\db\exception\PDOException $e) {
                    self::assertStringContainsString('IDENTITY_INSERT', $e->getMessage());
                }
                self::assertSame(0, Db::table($conn, $table)->count());
            }
            $number = Db::insertRow($conn, $table, ['biz_no' => self::isSqlServer() ? 0 : 42, 'tags' => '[1]'], 7, $now, 'biz_no');
            $text = Db::insertRow($conn, $table, ['tags' => '["1"]'], 7, $now, 'biz_no');
            if (!self::isSqlServer()) {
                self::assertSame(self::isPostgres() ? 1 : 42, $number);
            }
            self::assertSame([$number, $text], array_map(intval(...), Db::table($conn, $table)->order('biz_no')->column('biz_no')));
            self::assertSame($number + 1, $text);
            self::assertSame($number, Db::jsonContainsIfPresent(Db::table($conn, $table), 'tags', 1)->value('biz_no'));
            self::assertSame($text, Db::jsonContainsIfPresent(Db::table($conn, $table), 'tags', '1')->value('biz_no'));
            self::assertSame($text, Db::jsonContainsIfPresent(Db::table($conn, $table), 'tags', 1, true)->value('biz_no'));
            self::assertSame(2, Db::jsonContainsIfPresent(Db::table($conn, $table), 'tags', null)->count());
        } finally {
            $conn->execute("DROP TABLE {$table}");
            if (self::isPostgres()) {
                $conn->execute("DROP SEQUENCE IF EXISTS {$table}_seq");
            }
        }
    }

    public function testBitColumnsReadWriteAndZeroUpdate(): void
    {
        $conn = self::conn();
        $id = Db::insert($conn, 'system_menu', [
            'name' => 'it-bit-' . self::suffix(), 'permission' => 'it:bit', 'type' => 2, 'sort' => 0, 'parent_id' => 0,
            'path' => '', 'icon' => '#', 'status' => 0, 'visible' => false, 'keep_alive' => true, 'always_show' => false,
        ]);
        $menus = self::make(PermissionRepository::class)->selectMenusByIds($conn, [$id]);
        self::assertCount(1, $menus);
        self::assertSame([false, true, false], [$menus[0]->visible, $menus[0]->keepAlive, $menus[0]->alwaysShow]);

        // 零值更新：true → false 能写进 bit(1)
        Db::table($conn, 'system_menu')->where('id', '=', $id)->update(['keep_alive' => false, 'visible' => true]);
        // MySQL bit(1)、PostgreSQL bool、SQL Server bit 各按库里的值转成整数核对
        $cast = self::isPostgres() || self::isSqlServer() ? 'CAST(visible AS INTEGER) AS v, CAST(keep_alive AS INTEGER) AS k' : 'CAST(visible AS SIGNED) AS v, CAST(keep_alive AS SIGNED) AS k';
        $row = Db::table($conn, 'system_menu')->where('id', '=', $id)->field(new Raw($cast))->find();
        self::assertSame(['v' => 1, 'k' => 0], $row);
        $raw = Db::table($conn, 'system_menu')->where('id', '=', $id)->field('visible, keep_alive')->find();
        self::assertIsArray($raw);
        self::assertSame([true, false], [MenuDO::bit($raw['visible']), MenuDO::bit($raw['keep_alive'])]);
    }

    public function testAuditColumnsAndTimes(): void
    {
        $conn = self::conn();
        $before = new \DateTimeImmutable('now', new \DateTimeZone('Asia/Shanghai'));
        $id = Db::insert($conn, 'system_menu', [
            'name' => 'it-audit-' . self::suffix(), 'permission' => '', 'type' => 1, 'sort' => 0, 'parent_id' => 0,
            'status' => 0, 'create_time' => Db::formatTime($before), 'update_time' => Db::formatTime($before),
        ], 42);
        $row = Db::table($conn, 'system_menu')->where('id', '=', $id)->field('creator, updater, create_time, deleted')->find();
        self::assertIsArray($row);
        self::assertSame(['42', '42'], [$row['creator'], $row['updater']]);
        // SQL Server 的 datetime2 读成 7 位小数
        self::assertSame($before->format('Y-m-d H:i:s') . (self::isSqlServer() ? '.0000000' : ''), $row['create_time']);
        $parsed = Db::parseTime((string) $row['create_time'], new \DateTimeZone('Asia/Shanghai'));
        self::assertSame($before->getTimestamp(), $parsed?->getTimestamp());
        if (self::isPostgres()) {
            // PostgreSQL timestamp 存到微秒（Java 写入带小数的当前时间）：读取按秒截断（与 MySQL datetime 的精度一致）
            Db::table($conn, 'system_menu')->where('id', '=', $id)->update(['update_time' => $before->format('Y-m-d H:i:s') . '.654321']);
            $updated = Db::table($conn, 'system_menu')->where('id', '=', $id)->value('update_time');
            self::assertSame($before->format('Y-m-d H:i:s') . '.654321', $updated);
            self::assertSame($before->getTimestamp(), Db::parseTime((string) $updated, new \DateTimeZone('Asia/Shanghai'))?->getTimestamp());
        }

        // 逻辑删除：只改未删除的行，返回受影响行数
        self::assertSame(1, Db::markDeleted(Db::table($conn, 'system_menu')->where('id', '=', $id), 'system_menu'));
        self::assertSame(0, Db::markDeleted(Db::table($conn, 'system_menu')->where('id', '=', $id), 'system_menu'));
        self::assertSame([], self::make(PermissionRepository::class)->selectMenusByIds($conn, [$id]));
    }

    public function testTransactionRollbackLeavesNoRow(): void
    {
        $conn = self::conn();
        $name = 'it-tx-' . self::suffix();
        $thrown = null;
        try {
            Transactions::run($conn, static function () use ($conn, $name): void {
                Db::insert($conn, 'system_menu', ['name' => $name, 'permission' => '', 'type' => 1, 'sort' => 0, 'parent_id' => 0, 'status' => 0]);
                throw new \RuntimeException('回滚');
            });
        } catch (\RuntimeException $e) {
            $thrown = $e->getMessage();
        }
        self::assertSame('回滚', $thrown);
        self::assertSame(0, Db::table($conn, 'system_menu')->where('name', '=', $name)->count());

        $id = Transactions::run($conn, static fn(): int => Db::insert($conn, 'system_menu', ['name' => $name, 'permission' => '', 'type' => 1, 'sort' => 0, 'parent_id' => 0, 'status' => 0]));
        self::assertSame(1, Db::table($conn, 'system_menu')->where('id', '=', $id)->count());
    }

    public function testBcryptPrefixesInterop(): void
    {
        $users = self::make(AdminUserService::class);
        // 根 SQL 里 admin 的密码（Java BCryptPasswordEncoder，$2a$04$，明文 admin123）
        $java = Db::table(self::conn(), 'system_users')->where('id', '=', 1)->value('password');
        self::assertIsString($java);
        self::assertStringStartsWith('$2a$', $java);
        self::assertTrue($users->isPasswordMatch('admin123', $java));
        self::assertFalse($users->isPasswordMatch('admin124', $java));
        // PHP 生成的 $2y$ 与改写成 $2a$ 的同一哈希都能校验（Java BCrypt 同样接受 $2y$）
        $php = password_hash('pass1234', PASSWORD_BCRYPT, ['cost' => 4]);
        self::assertTrue($users->isPasswordMatch('pass1234', $php));
        self::assertTrue($users->isPasswordMatch('pass1234', '$2a$' . substr($php, 4)));
        self::assertFalse($users->isPasswordMatch('pass1234', 'plain'));
    }
}
