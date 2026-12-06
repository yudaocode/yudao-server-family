<?php

declare(strict_types=1);

namespace app\framework\db;

use think\db\BaseQuery;
use think\db\Connection;
use think\db\ConnectionInterface;

/**
 * ThinkORM 查询构造的统一入口：取表查询、逻辑删除条件、逻辑删除、插入与审计字段、时间格式。
 *
 * 只当查询构造器用，不用模型、全局查询范围与 SoftDelete（php/AGENTS.md 第 6 节）。
 * 芋道的 deleted 是 bit(1) 的 0 / 1 标志；ThinkORM 按列类型把 bit 绑定成整数。
 */
final class Db
{
    /** MySQL datetime 列的写入格式（不带小数秒，与读取的精度一致）。 */
    public const string DATETIME_FORMAT = 'Y-m-d H:i:s';

    public static function table(ConnectionInterface $conn, string $table): BaseQuery
    {
        if (!$conn instanceof Connection) {
            throw new \LogicException('不支持的数据库连接类型：' . $conn::class);
        }

        return $conn->newQuery()->table($table);
    }

    /**
     * 未删除的行：`表.deleted = 0`。
     */
    public static function notDeleted(BaseQuery $query, string $table): BaseQuery
    {
        return $query->where($table . '.deleted', '=', 0);
    }

    /**
     * 逻辑删除（MyBatis-Plus 逻辑删除）：只改未删除的行，返回受影响的行数。
     *
     * @param array<string, mixed> $extra 同时写入的列，如 updater
     */
    public static function markDeleted(BaseQuery $query, string $table, array $extra = []): int
    {
        return (int) $query->where($table . '.deleted', '=', 0)->update(['deleted' => 1] + $extra);
    }

    /**
     * 插入一行并返回自增主键。create_time、update_time 由调用方写入；operator 不为 null 时写 creator、updater
     * （DefaultDBFieldHandler 取当前登录用户），为 null 时两列取库默认值。
     *
     * @param array<string, mixed> $row
     */
    public static function insert(ConnectionInterface $conn, string $table, array $row, ?int $operator = null): int
    {
        if ($operator !== null) {
            $row['creator'] = (string) $operator;
            $row['updater'] = (string) $operator;
        }

        return (int) self::table($conn, $table)->insertGetId($row);
    }

    public static function formatTime(\DateTimeInterface $time): string
    {
        return $time->format(self::DATETIME_FORMAT);
    }

    /**
     * 读取 datetime 列：按显式配置的时区解释库里的墙上时间。
     */
    public static function parseTime(?string $value, \DateTimeZone $zone): ?\DateTimeImmutable
    {
        if ($value === null) {
            return null;
        }
        $time = \DateTimeImmutable::createFromFormat('!Y-m-d H:i:s', substr($value, 0, 19), $zone);
        if ($time === false) {
            throw new \UnexpectedValueException('无法解析的时间列');
        }

        return $time;
    }
}
