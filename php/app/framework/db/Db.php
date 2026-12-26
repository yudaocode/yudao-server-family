<?php

declare(strict_types=1);

namespace app\framework\db;

use app\framework\db\enums\DbType;
use app\framework\web\LocalDate;
use think\db\BaseQuery;
use think\db\Connection;
use think\db\ConnectionInterface;
use think\db\PDOConnection;
use think\db\Raw;

/**
 * ThinkORM 查询构造的统一入口：取表查询、逻辑删除条件、逻辑删除、插入与审计字段、时间格式。
 *
 * 只当查询构造器用，不用模型、全局查询范围与 SoftDelete（php/AGENTS.md 第 6 节）。
 * 芋道的 deleted 在 MySQL 是 bit(1)、在 PostgreSQL 是 int2，统一写 0 / 1；其余 bit(1) 列在 PostgreSQL 是 bool，
 * ThinkORM 按列类型绑定（bit、int2 为整数，bool 为布尔），读取经 bit() 判断。
 */
final class Db
{
    /** datetime（PostgreSQL 为 timestamp）列的写入格式（不带小数秒，与读取的精度一致）。 */
    public const string DATETIME_FORMAT = 'Y-m-d H:i:s';

    /**
     * PostgreSQL 上 @KeySequence 与「表名_seq」不同的表（Java 9be291b8：OAuth2RefreshTokenDO 取访问令牌的序列，同 Go
     * `db.sequenceOverrides`）。
     */
    private const array SEQUENCE_OVERRIDES = ['system_oauth2_refresh_token' => 'system_oauth2_access_token_seq'];

    /**
     * 连接是否为 PostgreSQL（YUDAO_DATABASE_URL 为 postgres://）。
     */
    public static function isPostgres(ConnectionInterface $conn): bool
    {
        return $conn instanceof Connection && $conn->getConfig('type') === DbType::POSTGRE_SQL;
    }

    public static function isSqlServer(ConnectionInterface $conn): bool
    {
        return $conn instanceof Connection && $conn->getConfig('type') === DbType::SQL_SERVER;
    }

    /** MySQL 与 MariaDB 使用共同支持的共享锁语法；SQL Server 用表提示把共享锁持有到事务结束。 */
    public static function sharedLock(ConnectionInterface $conn): string
    {
        return match (true) {
            self::isPostgres($conn) => 'FOR SHARE',
            self::isSqlServer($conn) => 'WITH (REPEATABLEREAD, ROWLOCK)',
            default => 'LOCK IN SHARE MODE',
        };
    }

    public static function table(ConnectionInterface $conn, string $table): BaseQuery
    {
        if (!$conn instanceof Connection) {
            throw new \LogicException('不支持的数据库连接类型：' . $conn::class);
        }

        return $conn->newQuery()->table($table);
    }

    /**
     * MyBatis-Plus selectOne：没有行返回 null，多于一行抛异常（Java TooManyResultsException），按系统异常返回。
     * rows 由查询限制最多取两行。
     *
     * @template T
     * @param array<T> $rows
     * @return T|null
     */
    public static function one(array $rows): mixed
    {
        if (count($rows) > 1) {
            throw new \RuntimeException('只应有一行，查到了多行');
        }

        return array_values($rows)[0] ?? null;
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
     * 插入一行并返回主键。create_time、update_time 由调用方写入；creator、updater 照 DefaultDBFieldHandler#insertFill：
     * row 里已有非 null 的值时保留，否则取 operator（当前登录用户），匿名请求写 SQL NULL——带填充的字段 MyBatis-Plus
     * 不按 null 跳过，总在 INSERT 列里（Java 9be291b8 双库实跑匿名登录签发的令牌两列为 NULL，
     * e2e/tests/test_auth_regressions.py UsernameAndAuditTest#test_token_audit_fields）。
     *
     * MySQL 由自增列生成主键。PostgreSQL 的表没有默认值，先取序列的 nextval 写入主键列再插入，对应 Java 在 PostgreSQL
     * 上的 IdType.INPUT + @KeySequence（MyBatis SelectKeyGenerator 插入前无条件覆盖主键，row 里带的 id 不生效）。
     *
     * @param array<string, mixed> $row
     */
    public static function insert(ConnectionInterface $conn, string $table, array $row, ?int $operator = null, string $primaryKey = 'id'): int
    {
        $filled = $operator === null ? null : (string) $operator;
        $row['creator'] ??= $filled;
        $row['updater'] ??= $filled;
        if (self::isPostgres($conn)) {
            $row[$primaryKey] = self::nextId($conn, $table);
            self::table($conn, $table)->insert($row);

            return $row[$primaryKey];
        }

        return (int) self::table($conn, $table)->insertGetId($row);
    }

    /**
     * PostgreSQL：表的主键序列（`表名_seq`，SEQUENCE_OVERRIDES 另行登记）取下一个值。
     */
    public static function nextId(ConnectionInterface $conn, string $table): int
    {
        if (!$conn instanceof PDOConnection) {
            throw new \LogicException('不支持的数据库连接类型：' . $conn::class);
        }
        $rows = $conn->query('SELECT nextval(?) AS id', [self::SEQUENCE_OVERRIDES[$table] ?? $table . '_seq']);

        return (int) ($rows[0]['id'] ?? throw new \RuntimeException('取主键序列失败：' . $table));
    }

    /**
     * 按 MyBatis-Plus insert 写入一行并返回实际写入的主键：值为 null 的列不写（取列默认值，对应默认的 NOT_NULL 字段策略）；
     * 审计字段按 DefaultDBFieldHandler#insertFill 填充：create_time、update_time 没给时取 now，creator、updater 见 insert
     * （匿名请求写 SQL NULL）。
     *
     * 主键（MySQL 为 IdType.AUTO）：row 带非 null 的 id 时照写（Service 由 BeanUtils 从请求 VO 拷来），主键冲突按写库失败抛出，
     * 由调用方事务回滚。id 非 0 时返回该值本身，不用 insertGetId 的返回值（那是驱动的 last insert id，不作为落盘主键的
     * 依据）；id 为 null 或 0 时由 MySQL 自增（未开 NO_AUTO_VALUE_ON_ZERO），返回生成的主键，同 MyBatis-Plus 回填。
     * id 为负数时照写后按系统异常：Connector/J 9.7.0 按 BIGINT UNSIGNED 回填生成键，MyBatis 3.5.19 取 Long 越界抛
     * ExecutorException，Java 没有事务的创建方法行已提交、有事务的回滚（Go 对基线依赖的实跑，go/AGENTS.md 第 13 节）。
     * PostgreSQL 一律取序列（见 insert），row 里的 id 不生效，返回序列值。SQL Server 不打开 IDENTITY_INSERT，写非 0 的 id
     * 由数据库拒绝（错误 544），按系统异常返回；0 按没有编号处理。
     *
     * @param array<string, mixed> $row
     */
    public static function insertRow(
        ConnectionInterface $conn,
        string $table,
        array $row,
        ?int $operator,
        \DateTimeInterface $now,
        string $primaryKey = 'id',
    ): int {
        $row = array_filter($row, static fn(mixed $value): bool => $value !== null);
        $row['create_time'] ??= self::formatTime($now);
        $row['update_time'] ??= self::formatTime($now);
        if (self::isPostgres($conn)) {
            return self::insert($conn, $table, $row, $operator, $primaryKey);
        }
        $explicit = isset($row[$primaryKey]) && (int) $row[$primaryKey] !== 0 ? (int) $row[$primaryKey] : null;
        if ($explicit === null && self::isSqlServer($conn)) {
            unset($row[$primaryKey]);
        }
        $generated = self::insert($conn, $table, $row, $operator, $primaryKey);
        if ($explicit !== null && $explicit < 0) {
            // 行已写入：调用方没有事务时保留，有事务时随之回滚（同 Java）
            throw new \RuntimeException('负数主键 ' . $explicit . ' 的回填生成键超出 Long 范围');
        }

        return $explicit ?? $generated;
    }

    /**
     * 按 MyBatis-Plus updateById / update(entity, wrapper) 更新：只写 values 给出的列（调用方只放非 null 的字段，或 Java
     * 用 FieldStrategy.ALWAYS 的列），并按 DefaultDBFieldHandler#updateFill 补 update_time 与 updater。带填充的 updater
     * 不按 null 跳过，总在 SET 里：values 没给时取 operator，匿名请求写 SQL NULL（Java 9be291b8 双库实跑匿名登录后
     * system_users.updater 为 NULL，e2e/tests/test_auth_regressions.py UsernameAndAuditTest#test_login_audit_fields_and_ip_width）。
     * query 是已经加好主键、租户与逻辑删除条件的查询，返回受影响的行数。
     *
     * @param array<string, mixed> $values
     */
    public static function updateRow(BaseQuery $query, array $values, ?int $operator, \DateTimeInterface $now): int
    {
        $values['update_time'] = self::formatTime($now);
        $values['updater'] ??= $operator === null ? null : (string) $operator;

        return (int) $query->update($values);
    }

    /**
     * 逻辑删除并按 updateFill 补 update_time 与 updater：实体继承 BaseDO 时，MyBatis-Plus 3.5.18.1 的 deleteById、
     * deleteByIds 生成 `SET updater=?, update_time=?, deleted=1 ... AND deleted=0`（Go 已实测）。只改未删除的行。
     * 没有登录用户时 updater 照样出现在 SET 里、写成 SQL NULL（Java 9be291b8 双库实跑匿名刷新过期令牌，
     * e2e/tests/test_system_compat.py OAuth2DeleteAuditTest#test_expired_refresh_token）。
     */
    public static function markDeletedBy(BaseQuery $query, string $table, ?int $operator, \DateTimeInterface $now): int
    {
        return self::markDeleted($query, $table, [
            'update_time' => self::formatTime($now),
            'updater' => $operator === null ? null : (string) $operator,
        ]);
    }

    /**
     * 物理删除 column 早于「当前墙上时间减 exceedDay 天」的行（Java `LocalDateTime.now().minusDays(exceedDay)`，
     * SqlDialectUtils#deleteBatchByLessThan 的批量删除）：每批最多 deleteLimit 行，一批不满即到底，最多循环 Short.MAX_VALUE
     * 批。截止值按墙上日期时间做日历减法，不再经过时区规则（夏令时跳过的时刻照样保留），以文本与列的墙上值比较。
     * 不带租户与逻辑删除条件（Java 的清理处理器是 @TenantIgnore，物理删除全部行）。返回删除的总行数。PostgreSQL 的
     * DELETE 不支持 LIMIT，按主键子查询加 LIMIT（SqlDialectUtils，同 Go `db.DeleteBatchByLessThan`）；table、column
     * 是调用方的常量。
     */
    public static function cleanBefore(ConnectionInterface $conn, string $table, string $column, \DateTimeInterface $now, int $exceedDay, int $deleteLimit): int
    {
        $cutoff = (new \DateTimeImmutable($now->format('Y-m-d H:i:s.u'), new \DateTimeZone('UTC')))
            ->sub(new \DateInterval('P' . $exceedDay . 'D'))
            ->format('Y-m-d H:i:s.u');
        $count = 0;
        for ($i = 0; $i < 32767; $i++) {
            $deleted = match (true) {
                self::isPostgres($conn) && $conn instanceof PDOConnection => $conn->execute('DELETE FROM ' . $table
                    . ' WHERE id IN (SELECT id FROM ' . $table . ' WHERE ' . $column . ' < ? LIMIT ' . $deleteLimit . ')', [$cutoff]),
                self::isSqlServer($conn) && $conn instanceof PDOConnection => $conn->execute('DELETE TOP (' . $deleteLimit . ') FROM ' . $table
                    . ' WHERE ' . $column . ' < ?', [$cutoff]),
                default => (int) self::table($conn, $table)->where($column, '<', $cutoff)->limit($deleteLimit)->delete(),
            };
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
     * 生成的多选条件，按 JSON 成员类型匹配，列名来自生成表结构。
     */
    public static function jsonContainsIfPresent(BaseQuery $query, string $column, string|int|bool|null $value, bool $negate = false): BaseQuery
    {
        if ($value === null) {
            return $query;
        }
        if (self::isSqlServer($query->getConnection())) {
            // OPENJSON 的 type：1 文本、2 数字、3 布尔。列为 NULL 时两种条件都不成立，同 JSON_CONTAINS
            $name = '[' . str_replace(']', ']]', $column) . ']';
            $type = is_string($value) ? 1 : (is_int($value) ? 2 : 3);

            return $query->whereRaw($name . ' IS NOT NULL AND ' . ($negate ? 'NOT ' : '') . 'EXISTS (SELECT 1 FROM OPENJSON(' . $name
                . ') WHERE [type] = ' . $type . ' AND [value] = ?)', [is_string($value) ? $value : json_encode($value, JSON_THROW_ON_ERROR)]);
        }
        if (self::isPostgres($query->getConnection())) {
            $sql = 'CAST("' . str_replace('"', '""', $column) . '" AS jsonb) @> CAST(? AS jsonb)';
            if ($negate) {
                // MogDB 把 NOT (a @> b) 改写成 a <@ b，结果不对
                return $query->whereRaw('(' . $sql . ') IS FALSE', [json_encode($value, JSON_THROW_ON_ERROR)]);
            }
        } else {
            $sql = 'JSON_CONTAINS(`' . str_replace('`', '``', $column) . '`, ?)';
        }

        return $query->whereRaw($negate ? 'NOT (' . $sql . ')' : $sql, [json_encode($value, JSON_THROW_ON_ERROR)]);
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
     * SqlDialectUtils 的 FIND_IN_SET：逗号分隔的列含有 value 这一项。MySQL `FIND_IN_SET(?, 列) > 0`，PostgreSQL
     * `POSITION(',' || ? || ',' IN ',' || 列 || ',') > 0`（同 Go `db.FindInSet`）；column 是调用方的常量。
     */
    public static function findInSet(BaseQuery $query, string $column, string $value): BaseQuery
    {
        if (self::isPostgres($query->getConnection())) {
            return $query->whereRaw("POSITION(',' || CAST(? AS VARCHAR) || ',' IN ',' || " . $column . " || ',') > 0", [$value]);
        }

        if (self::isSqlServer($query->getConnection())) {
            return $query->whereRaw("CHARINDEX(',' + CAST(? AS nvarchar(255)) + ',', ',' + " . $column . " + ',') > 0", [$value]);
        }

        return $query->whereRaw('FIND_IN_SET(?, ' . $column . ') > 0', [$value]);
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
     * 写入二进制列（MySQL blob、PostgreSQL bytea）的值。PostgreSQL 的原生预处理把字符串参数按文本发送，非 UTF-8 的字节
     * 会被拒绝，改为 `decode(十六进制, 'hex')`，SQL Server 同理用 CONVERT；MySQL 照原样绑定。
     */
    public static function binary(ConnectionInterface $conn, string $bytes): string|Raw
    {
        return match (true) {
            self::isPostgres($conn) => new Raw("decode(?, 'hex')", [bin2hex($bytes)]),
            self::isSqlServer($conn) => new Raw('CONVERT(varbinary(max), CAST(? AS varchar(max)), 2)', [bin2hex($bytes)]),
            default => $bytes,
        };
    }

    /**
     * 读取二进制列：pdo_pgsql 把 bytea 读成流，MySQL 读成字符串。
     */
    public static function readBinary(mixed $value): ?string
    {
        if ($value === null) {
            return null;
        }
        if (is_resource($value)) {
            $bytes = stream_get_contents($value);
            if ($bytes === false) {
                throw new \RuntimeException('读取二进制列失败');
            }

            return $bytes;
        }

        return is_scalar($value) ? (string) $value : throw new \UnexpectedValueException('无法读取的二进制列');
    }

    /**
     * 读取 bit(1) 列：原生预处理读成整数，模拟预处理时是单字节字符串，两种都按非零为真；PostgreSQL 的 bool 列读成布尔。
     */
    public static function bit(mixed $value): bool
    {
        if (is_bool($value)) {
            return $value;
        }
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
     * 读取 datetime（PostgreSQL 为 timestamp）列：按显式配置的时区解释库里的墙上时间。MySQL datetime 只到秒；PostgreSQL
     * 存到微秒（Java 与请求给出的带小数时间原样写入），小数秒照读，响应的毫秒时间戳与 Java 读同一行相同。
     */
    public static function parseTime(?string $value, \DateTimeZone $zone): ?\DateTimeImmutable
    {
        if ($value === null) {
            return null;
        }
        if (preg_match('/^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?/', $value, $parts) !== 1) {
            throw new \UnexpectedValueException('无法解析的时间列');
        }
        $time = \DateTimeImmutable::createFromFormat('!Y-m-d H:i:s.u', $parts[1] . '.' . str_pad($parts[2] ?? '', 6, '0'), $zone);
        if ($time === false) {
            throw new \UnexpectedValueException('无法解析的时间列');
        }

        return $time;
    }
}
