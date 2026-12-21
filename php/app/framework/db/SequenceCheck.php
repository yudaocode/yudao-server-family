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
 * 判断不了的情形不算正常（2026-12-15 复核 5cf1aca 的受限账号与行级安全实测；2026-12-21 按 33144e8 PHP 执行清单 R1-GLM-02/03、
 * R1-NEON-04 补齐）：
 * - 读不到确切的下一个值：账号既没有序列的 SELECT 也没有 USAGE 权限（读不到序列状态，分不清是否取过号）；只有 USAGE 且序列
 *   未取过号（pg_sequences.last_value 为空）；序列的步长不是 1（根 SQL 都是默认步长 1，校准脚本只支持步长 1，见脚本开头的拒绝）；
 *   读序列本身出错。
 * - 候选表对当前账号启用了行级安全（`row_security_active`，只读、不改会话设置），MAX 只看到策略放行的行、已用编号可能偏小。
 * - 候选表读不到（没有 SELECT 权限等）：记下表与错误，其余表与另一条序列照常检查，不中断整轮。
 * 后两种看到的已用编号已经不小于下一个值时仍是落后（真实编号只会更大），说明里同样列出这些表。
 */
final class SequenceCheck
{
    /** 校准脚本（相对仓库根目录）。 */
    public const string AFTER_IMPORT_SCRIPT = 'php/deploy/postgresql-after-import.sql';

    /**
     * @return list<array{sequence: string, used: int, next: ?int, unknown: ?string, lagging: bool, hidden: list<string>, unreadable: array<string, string>, effect: string}>
     *     MySQL 时为空。next 为 null 表示读不到确切的下一个值，原因在 unknown，这时 lagging 为 false；hidden 是对当前账号启用了
     *     行级安全的候选表、unreadable 是读不到的候选表（表名 => 错误），used 只算到读得到、看得见的行
     */
    public static function inspect(ConnectionInterface $conn): array
    {
        if (!Db::isPostgres($conn)) {
            return [];
        }
        if (!$conn instanceof PDOConnection) {
            throw new \LogicException('不支持的数据库连接类型：' . $conn::class);
        }
        // openGauss 5.0 的兼容版本为 9.2，没有 PostgreSQL 的分区目录和 row_security_active。
        // 只要表开启行级安全就保守地标记为可能读不全，包括当前账号是属主的情况。
        $legacy = version_compare((string) $conn->connect()->getAttribute(\PDO::ATTR_SERVER_VERSION), '10', '<');
        $partition = $legacy ? '' : 'AND (NOT c.relispartition
            OR (SELECT root.relnamespace FROM pg_catalog.pg_class root WHERE root.oid = pg_catalog.pg_partition_root(c.oid)) <> n.oid)';
        $security = $legacy
            ? "EXISTS (SELECT 1 FROM pg_options_to_table((SELECT reloptions FROM pg_class WHERE oid = ?::regclass))
                WHERE option_name = 'enable_rowsecurity' AND option_value::boolean)"
            : 'row_security_active(?::regclass)';
        $tenantColumns = [['system_tenant', 'id']];
        $rows = $conn->query("SELECT CAST(c.relname AS text) AS name FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
            WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') {$partition}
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
            $unreadable = [];
            foreach ($columns as [$table, $column]) {
                try {
                    $row = $conn->query('SELECT CAST(MAX(' . self::quote($column) . ") AS BIGINT) AS used, {$security} AS hidden FROM "
                        . self::quote($table), [self::quote($table)])[0] ?? [];
                } catch (\Exception $e) {
                    // 自动提交下单条语句失败不影响后续语句
                    $unreadable[$table] = self::firstLine($e);
                    continue;
                }
                $used = max($used, (int) ($row['used'] ?? 0));
                if (self::truthy($row['hidden'] ?? false)) {
                    $hidden[] = $table;
                }
            }
            try {
                [$next, $unknown] = self::nextValue($conn, $sequence, $legacy);
            } catch (\Exception $e) {
                [$next, $unknown] = [null, '读取序列出错：' . self::firstLine($e)];
            }
            $result[] = ['sequence' => $sequence, 'used' => $used, 'next' => $next, 'unknown' => $unknown,
                'lagging' => $next !== null && $next <= $used, 'hidden' => $hidden, 'unreadable' => $unreadable, 'effect' => $effect];
        }

        return $result;
    }

    /**
     * 判断不了（不算正常）：读不到下一个值，或没有看到落后但有候选表受行级安全限制、读不到。
     *
     * @param array{sequence: string, used: int, next: ?int, unknown: ?string, lagging: bool, hidden: list<string>, unreadable: array<string, string>, effect: string} $item
     */
    public static function undetermined(array $item): bool
    {
        return $item['next'] === null || (!$item['lagging'] && ($item['hidden'] !== [] || $item['unreadable'] !== []));
    }

    /**
     * 一项检查结果的说明（启动日志、`yudao:db-check` 的输出）。
     *
     * @param array{sequence: string, used: int, next: ?int, unknown: ?string, lagging: bool, hidden: list<string>, unreadable: array<string, string>, effect: string} $item
     */
    public static function describe(array $item): string
    {
        $partial = $item['hidden'] !== [] || $item['unreadable'] !== [];
        $notes = '';
        if ($item['hidden'] !== []) {
            $notes .= '；表 ' . implode('、', $item['hidden']) . ' 对当前账号启用了行级安全，已用编号只算到可见的行';
        }
        if ($item['unreadable'] !== []) {
            $tables = [];
            foreach ($item['unreadable'] as $table => $error) {
                $tables[] = $table . '（' . $error . '）';
            }
            $notes .= '；表 ' . implode('、', $tables) . ' 读不到，已用编号未计入';
        }
        if ($partial) {
            $notes .= '，请用能读全部候选表且不受策略限制的账号（表的属主、BYPASSRLS 或超级用户）检查';
        }
        $usedText = ($partial ? '可见的已用编号 ' : '已用编号 ') . $item['used'];
        if ($item['next'] === null) {
            return $item['sequence'] . '：读不到下一个值（' . $item['unknown'] . '），' . $usedText . '，未判断' . $notes;
        }
        if (!$item['lagging']) {
            return $item['sequence'] . '：下一个值 ' . $item['next'] . '，' . $usedText . ($partial ? '，未判断' . $notes : '，正常');
        }

        return $item['sequence'] . '：下一个值 ' . $item['next'] . ' 不大于' . $usedText . ($partial ? '（实际只会更大）' : '') . '，' . $item['effect']
            . '。请部署方停止全部写入后校准序列（只前移，以下命令仅用于 PostgreSQL，openGauss 请按实际已用编号单独校准）：psql -X -v ON_ERROR_STOP=1 -d <库名> -f '
            . self::AFTER_IMPORT_SCRIPT . $notes;
    }

    /**
     * 序列的下一个值（同 Rust next_value）：有 SELECT 权限时读序列的 last_value、is_called；只有 USAGE 时读 pg_sequences，
     * 它的 last_value 在序列未取过号时为空，分不清下一个值；两种权限都没有时 pg_sequences.last_value 恒为空，读不到序列状态。
     * 步长不是 1 时不推算（校准脚本只支持步长 1）。序列名按 search_path 解析，同 nextval。
     *
     * @return array{?int, ?string} [下一个值, 读不到时的原因]
     */
    private static function nextValue(PDOConnection $conn, string $sequence, bool $legacy): array
    {
        // 旧版没有 pg_sequences，步长与取号状态都在序列本身，只有 USAGE 权限时无法判断。
        $row = $legacy
            ? $conn->query('SELECT last_value, increment_by, is_called FROM ' . self::quote($sequence)
                . ' WHERE (SELECT relnamespace FROM pg_class WHERE oid = ?::regclass) = '
                . '(SELECT oid FROM pg_namespace WHERE nspname = current_schema())', [$sequence])[0] ?? null
            : $conn->query("SELECT s.last_value, s.increment_by, has_sequence_privilege(c.oid, 'SELECT') AS selectable,
                has_sequence_privilege(c.oid, 'USAGE') AS usable
            FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_catalog.pg_sequences s ON s.schemaname = n.nspname AND s.sequencename = c.relname
            WHERE c.oid = to_regclass(?) AND n.nspname = current_schema()", [$sequence])[0] ?? null;
        if ($row === null) {
            return [null, '当前 schema 下找不到该序列'];
        }
        $increment = (int) $row['increment_by'];
        if ($increment !== 1) {
            return [null, '步长是 ' . $increment . '，不是根 SQL 的默认步长 1；校准脚本只支持步长 1，请先恢复步长'];
        }
        if ($legacy || self::truthy($row['selectable'])) {
            $state = $legacy ? $row : $conn->query('SELECT last_value, is_called FROM ' . self::quote($sequence))[0]
                ?? throw new \RuntimeException('读不到序列 ' . $sequence);

            return [(int) $state['last_value'] + (self::truthy($state['is_called']) ? 1 : 0), null];
        }
        if (!self::truthy($row['usable'])) {
            return [null, '账号既没有该序列的 SELECT 也没有 USAGE 权限，读不到序列状态'];
        }

        return $row['last_value'] === null
            ? [null, '账号只有该序列的 USAGE 权限且序列未取过号，分不清下一个值']
            : [(int) $row['last_value'] + 1, null];
    }

    private static function firstLine(\Throwable $e): string
    {
        return strtok($e->getMessage(), "\n") ?: $e::class;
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
