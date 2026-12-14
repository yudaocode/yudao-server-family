<?php

declare(strict_types=1);

namespace app\framework\db;

use app\framework\web\LocalDate;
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

    /**
     * 按 MyBatis-Plus insert 写入一行并返回实际写入的主键：值为 null 的列不写（取列默认值，对应默认的 NOT_NULL 字段策略）；
     * 审计字段按 DefaultDBFieldHandler#insertFill 填充：create_time、update_time 没给时取 now，operator 不为 null 时
     * 写 creator、updater（匿名请求不写）。
     *
     * 主键（IdType.AUTO）：row 带非 null 的 id 时照写（Service 由 BeanUtils 从请求 VO 拷来），主键冲突按写库失败抛出，
     * 由调用方事务回滚。id 非 0 时返回该值本身，不用 insertGetId 的返回值（那是驱动的 last insert id，不作为落盘主键的
     * 依据）；id 为 null 或 0 时由 MySQL 自增（未开 NO_AUTO_VALUE_ON_ZERO），返回生成的主键，同 MyBatis-Plus 回填。
     * id 为负数时照写后按系统异常：Connector/J 9.7.0 按 BIGINT UNSIGNED 回填生成键，MyBatis 3.5.19 取 Long 越界抛
     * ExecutorException，Java 没有事务的创建方法行已提交、有事务的回滚（Go 对基线依赖的实跑，go/AGENTS.md 第 13 节）。
     *
     * @param array<string, mixed> $row
     */
    public static function insertRow(ConnectionInterface $conn, string $table, array $row, ?int $operator, \DateTimeInterface $now): int
    {
        $row = array_filter($row, static fn(mixed $value): bool => $value !== null);
        $row['create_time'] ??= self::formatTime($now);
        $row['update_time'] ??= self::formatTime($now);
        $explicit = isset($row['id']) && (int) $row['id'] !== 0 ? (int) $row['id'] : null;
        $generated = self::insert($conn, $table, $row, $operator);
        if ($explicit !== null && $explicit < 0) {
            // 行已写入：调用方没有事务时保留，有事务时随之回滚（同 Java）
            throw new \RuntimeException('负数主键 ' . $explicit . ' 的回填生成键超出 Long 范围');
        }

        return $explicit ?? $generated;
    }

    /**
     * 按 MyBatis-Plus updateById / update(entity, wrapper) 更新：只写 values 给出的列（调用方只放非 null 的字段，或 Java
     * 用 FieldStrategy.ALWAYS 的列），并按 DefaultDBFieldHandler#updateFill 补 update_time 与 updater。query 是已经
     * 加好主键、租户与逻辑删除条件的查询，返回受影响的行数。
     *
     * @param array<string, mixed> $values
     */
    public static function updateRow(BaseQuery $query, array $values, ?int $operator, \DateTimeInterface $now): int
    {
        $values['update_time'] = self::formatTime($now);
        if ($operator !== null) {
            $values['updater'] = (string) $operator;
        }

        return (int) $query->update($values);
    }

    /**
     * 逻辑删除并按 updateFill 补 update_time 与 updater：实体继承 BaseDO 时，MyBatis-Plus 3.5.18.1 的 deleteById、
     * deleteByIds 生成 `SET updater=?, update_time=?, deleted=1 ... AND deleted=0`（Go 已实测）。只改未删除的行。
     */
    public static function markDeletedBy(BaseQuery $query, string $table, ?int $operator, \DateTimeInterface $now): int
    {
        $extra = ['update_time' => self::formatTime($now)];
        if ($operator !== null) {
            $extra['updater'] = (string) $operator;
        }

        return self::markDeleted($query, $table, $extra);
    }

    /**
     * 物理删除 column 早于「当前墙上时间减 exceedDay 天」的行（Java `LocalDateTime.now().minusDays(exceedDay)`，
     * SqlDialectUtils#deleteBatchByLessThan 的批量删除）：每批最多 deleteLimit 行，一批不满即到底，最多循环 Short.MAX_VALUE
     * 批。截止值按墙上日期时间做日历减法，不再经过时区规则（夏令时跳过的时刻照样保留），以文本与列的墙上值比较。
     * 不带租户与逻辑删除条件（Java 的清理处理器是 @TenantIgnore，物理删除全部行）。返回删除的总行数。
     */
    public static function cleanBefore(ConnectionInterface $conn, string $table, string $column, \DateTimeInterface $now, int $exceedDay, int $deleteLimit): int
    {
        $cutoff = (new \DateTimeImmutable($now->format('Y-m-d H:i:s.u'), new \DateTimeZone('UTC')))
            ->sub(new \DateInterval('P' . $exceedDay . 'D'))
            ->format('Y-m-d H:i:s.u');
        $count = 0;
        for ($i = 0; $i < 32767; $i++) {
            $deleted = (int) self::table($conn, $table)->where($column, '<', $cutoff)->limit($deleteLimit)->delete();
            $count += $deleted;
            if ($deleted < $deleteLimit) {
                break;
            }
        }

        return $count;
    }

    /**
     * likeIfPresent：值有文字（Spring StringUtils.hasText）时加 `column LIKE '%值%'`，值原样匹配（与 MyBatis-Plus
     * 一样不转义 % 与 _）。
     */
    public static function likeIfPresent(BaseQuery $query, string $column, ?string $value): BaseQuery
    {
        if ($value === null || !self::hasText($value)) {
            return $query;
        }

        return $query->whereLike($column, '%' . $value . '%');
    }

    /**
     * eqIfPresent：值非 null（字符串还要非空串）时加 `column = 值`。
     */
    public static function eqIfPresent(BaseQuery $query, string $column, int|string|bool|null $value): BaseQuery
    {
        if ($value === null || $value === '') {
            return $query;
        }

        return $query->where($column, '=', $value);
    }

    /**
     * betweenIfPresent：两端都有时 BETWEEN，只有一端时 >= 或 <=。
     */
    public static function betweenIfPresent(BaseQuery $query, string $column, ?\DateTimeInterface $from, ?\DateTimeInterface $to): BaseQuery
    {
        if ($from !== null && $to !== null) {
            return $query->whereBetween($column, [self::formatTime($from), self::formatTime($to)]);
        }
        if ($from !== null) {
            return $query->where($column, '>=', self::formatTime($from));
        }
        if ($to !== null) {
            return $query->where($column, '<=', self::formatTime($to));
        }

        return $query;
    }

    /**
     * DATE 列的 betweenIfPresent（LocalDate[] 条件）：两端按 `yyyy-MM-dd` 比较。
     */
    public static function betweenDatesIfPresent(BaseQuery $query, string $column, ?LocalDate $from, ?LocalDate $to): BaseQuery
    {
        if ($from !== null && $to !== null) {
            return $query->whereBetween($column, [$from->toString(), $to->toString()]);
        }
        if ($from !== null) {
            return $query->where($column, '>=', $from->toString());
        }
        if ($to !== null) {
            return $query->where($column, '<=', $to->toString());
        }

        return $query;
    }

    /**
     * Spring StringUtils.hasText：含有任一不是 Character.isWhitespace 的字符。
     */
    public static function hasText(string $value): bool
    {
        $stripped = preg_replace('/[\t\n\x{0B}\f\r\x{1C}-\x{1F}\p{Zl}\p{Zp}]|(?![\x{A0}\x{2007}\x{202F}])\p{Zs}/u', '', $value);

        return ($stripped ?? $value) !== '';
    }

    /**
     * 读取 bit(1) 列：原生预处理读成整数，模拟预处理时是单字节字符串，两种都按非零为真。
     */
    public static function bit(mixed $value): bool
    {
        if (is_string($value) && strlen($value) === 1 && !ctype_digit($value)) {
            return ord($value) !== 0;
        }

        return (int) $value !== 0;
    }

    public static function formatTime(\DateTimeInterface $time): string
    {
        return $time->format(self::DATETIME_FORMAT);
    }

    /**
     * 读取 date 列（LocalDate）：库里的 `YYYY-MM-DD`，没有时区。
     */
    public static function parseDate(?string $value): ?LocalDate
    {
        if ($value === null) {
            return null;
        }

        return LocalDate::parse($value) ?? throw new \UnexpectedValueException('无法解析的日期列');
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
