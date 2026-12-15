<?php

declare(strict_types=1);

namespace app\framework\db;

use think\db\ConnectionInterface;
use think\db\PDOConnection;

/**
 * PostgreSQL 序列的只读检查（php/AGENTS.md 第 13 节「PostgreSQL 主业务库」）：序列的下一个值要大于取自它的编号已用的最大值，
 * 否则新写入撞上已有的编号。只读，不推进序列；MySQL 用自增列，不检查。照 Rust `framework/db/schema.rs` 的 check_sequences。
 *
 * - `system_tenant_seq`：已用编号取 system_tenant 的主键与当前 schema 里整数 `tenant_id` 列的最大值（候选同部署脚本，从
 *   pg_catalog 列出）。原样导入根 SQL 时下一个值是 167，而种子 system_role 已有租户 167～172 的角色，首次创建租户报
 *   1_002_002_001（Java 同样如此，属于部署前提）。
 * - `system_oauth2_access_token_seq`：访问令牌与刷新令牌两张表的主键（Java 两个 DO 的 @KeySequence 都是它）。
 *
 * 落后时由部署方执行 AFTER_IMPORT_SCRIPT 校准。先读各表的最大编号、再读序列：序列只前进，检查期间别的进程照常取号不会误报。
 *
 * 判断不了的两种情形不算正常（2026-12-15，复核 5cf1aca 的受限账号与行级安全实测）：读不到确切的下一个值（账号没有序列的
 * SELECT 权限且序列未取过号）；候选表对当前账号启用了行级安全（`row_security_active`，只读、不改会话设置），MAX 只看到
 * 策略放行的行、已用编号可能偏小。后者看到的已用编号已经不小于下一个值时仍是落后（真实编号只会更大）。
 */
final class SequenceCheck
{
    /** 校准脚本（相对仓库根目录）。 */
    public const string AFTER_IMPORT_SCRIPT = 'php/deploy/postgresql-after-import.sql';

    /**
     * @return list<array{sequence: string, used: int, next: ?int, lagging: bool, hidden: list<string>, effect: string}>
     *     MySQL 时为空。next 为 null 表示读不到确切的下一个值（账号没有序列的 SELECT 权限且序列未取过号），这时 lagging 为
     *     false；hidden 是对当前账号启用了行级安全的候选表（used 只算到可见的行）
     */
    public static function inspect(ConnectionInterface $conn): array
    {
        if (!Db::isPostgres($conn)) {
            return [];
        }
        if (!$conn instanceof PDOConnection) {
            throw new \LogicException('不支持的数据库连接类型：' . $conn::class);
        }
        $tenantColumns = [['system_tenant', 'id']];
        $rows = $conn->query("SELECT CAST(c.relname AS text) AS name FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
            WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND NOT c.relispartition
              AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
              AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
            ORDER BY 1");
        foreach ($rows as $row) {
            $tenantColumns[] = [(string) $row['name'], 'tenant_id'];
        }
        $checks = [
            ['system_tenant_seq', $tenantColumns, '经接口创建租户会取到已被占用的租户编号（原样导入时报 1_002_002_001「已经存在名为【租户管理员】的角色」，事务回滚）'],
            ['system_oauth2_access_token_seq', [['system_oauth2_access_token', 'id'], ['system_oauth2_refresh_token', 'id']], '登录签发令牌时主键冲突（系统异常）'],
        ];
        $result = [];
        foreach ($checks as [$sequence, $columns, $effect]) {
            $used = 0;
            $hidden = [];
            foreach ($columns as [$table, $column]) {
                $row = $conn->query('SELECT CAST(MAX(' . self::quote($column) . ') AS BIGINT) AS used, row_security_active(?::regclass) AS hidden FROM '
                    . self::quote($table), [self::quote($table)])[0] ?? [];
                $used = max($used, (int) ($row['used'] ?? 0));
                if (self::truthy($row['hidden'] ?? false)) {
                    $hidden[] = $table;
                }
            }
            $next = self::nextValue($conn, $sequence);
            $result[] = ['sequence' => $sequence, 'used' => $used, 'next' => $next, 'lagging' => $next !== null && $next <= $used,
                'hidden' => $hidden, 'effect' => $effect];
        }

        return $result;
    }

    /**
     * 判断不了（不算正常）：读不到下一个值，或没有看到落后但有候选表受行级安全限制。
     *
     * @param array{sequence: string, used: int, next: ?int, lagging: bool, hidden: list<string>, effect: string} $item
     */
    public static function undetermined(array $item): bool
    {
        return $item['next'] === null || (!$item['lagging'] && $item['hidden'] !== []);
    }

    /**
     * 一项检查结果的说明（启动日志、`yudao:db-check` 的输出）。
     *
     * @param array{sequence: string, used: int, next: ?int, lagging: bool, hidden: list<string>, effect: string} $item
     */
    public static function describe(array $item): string
    {
        $hidden = $item['hidden'] === [] ? '' : '；表 ' . implode('、', $item['hidden'])
            . ' 对当前账号启用了行级安全，已用编号只算到可见的行，请用不受策略限制的账号（表的属主、BYPASSRLS 或超级用户）检查';
        if ($item['next'] === null) {
            return $item['sequence'] . '：读不到下一个值（账号没有该序列的 SELECT 权限且序列未取过号），已用编号 ' . $item['used'] . '，未判断' . $hidden;
        }
        if (!$item['lagging']) {
            return $item['sequence'] . '：下一个值 ' . $item['next'] . '，已用编号 ' . $item['used'] . ($hidden === '' ? '，正常' : '，未判断' . $hidden);
        }

        return $item['sequence'] . '：下一个值 ' . $item['next'] . ' 不大于已用编号 ' . $item['used'] . '，' . $item['effect']
            . '。请部署方停止全部写入后执行 ' . self::AFTER_IMPORT_SCRIPT . ' 校准（只前移、可重复执行，psql -X -v ON_ERROR_STOP=1 -d <库名> -f '
            . self::AFTER_IMPORT_SCRIPT . '）';
    }

    /**
     * 序列的下一个值（同 Rust next_value）：有 SELECT 权限时读序列的 last_value、is_called；只有 USAGE 时读 pg_sequences，
     * 它的 last_value 在序列未取过号时为空，分不清下一个值，返回 null。序列名按 search_path 解析，同 nextval。
     */
    private static function nextValue(PDOConnection $conn, string $sequence): ?int
    {
        $row = $conn->query("SELECT s.last_value, s.increment_by, has_sequence_privilege(c.oid, 'SELECT') AS selectable
            FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_catalog.pg_sequences s ON s.schemaname = n.nspname AND s.sequencename = c.relname
            WHERE c.oid = to_regclass(?)", [$sequence])[0] ?? throw new \RuntimeException('找不到序列 ' . $sequence);
        $increment = (int) $row['increment_by'];
        if (self::truthy($row['selectable'])) {
            $state = $conn->query('SELECT last_value, is_called FROM ' . self::quote($sequence))[0]
                ?? throw new \RuntimeException('读不到序列 ' . $sequence);

            return (int) $state['last_value'] + (self::truthy($state['is_called']) ? $increment : 0);
        }

        return $row['last_value'] === null ? null : (int) $row['last_value'] + $increment;
    }

    /** PDO 读出的 PostgreSQL 布尔。 */
    private static function truthy(mixed $value): bool
    {
        return $value === true || $value === 't' || $value === 1;
    }

    private static function quote(string $identifier): string
    {
        return '"' . str_replace('"', '""', $identifier) . '"';
    }
}
