<?php

declare(strict_types=1);

namespace app\framework\db;

/**
 * 按列类型统一读取结果，与 pdo_mysql、pdo_pgsql 一致：pdo_sqlsrv 的 bigint、pdo_oci 的整数 NUMBER 读成整数，Oracle 的小数
 * 补上前导 0，CLOB 读成字符串。只处理 ThinkORM 用到的 FETCH_ASSOC 与 fetchColumn。
 */
final class TypedStatement extends \PDOStatement
{
    /** @var array<int, array{string, \Closure(mixed): mixed}>|null 列序号 => 列名、转换 */
    private ?array $converters = null;

    private function __construct() {}

    /** @param array<int|string, mixed>|null $params */
    public function execute(?array $params = null): bool
    {
        $this->converters = null;

        return parent::execute($params);
    }

    public function nextRowset(): bool
    {
        $this->converters = null;

        return parent::nextRowset();
    }

    public function fetch(int $mode = \PDO::FETCH_DEFAULT, int $cursorOrientation = \PDO::FETCH_ORI_NEXT, int $cursorOffset = 0): mixed
    {
        $row = parent::fetch($mode, $cursorOrientation, $cursorOffset);

        return $mode === \PDO::FETCH_ASSOC && is_array($row) ? $this->convert($row) : $row;
    }

    public function fetchAll(int $mode = \PDO::FETCH_DEFAULT, mixed ...$args): array
    {
        $rows = parent::fetchAll($mode, ...$args);

        return $mode === \PDO::FETCH_ASSOC && $rows !== [] && $this->converters() !== [] ? array_map($this->convert(...), $rows) : $rows;
    }

    public function fetchColumn(int $column = 0): mixed
    {
        $value = parent::fetchColumn($column);
        $converter = $value === null || $value === false ? null : ($this->converters()[$column][1] ?? null);

        return $converter === null ? $value : $converter($value);
    }

    /**
     * @param array<string, mixed> $row
     * @return array<string, mixed>
     */
    private function convert(array $row): array
    {
        foreach ($this->converters() as [$name, $converter]) {
            if (isset($row[$name])) {
                $row[$name] = $converter($row[$name]);
            }
        }

        return $row;
    }

    /** @return array<int, array{string, \Closure(mixed): mixed}> */
    private function converters(): array
    {
        if ($this->converters !== null) {
            return $this->converters;
        }
        $this->converters = [];
        for ($i = 0; $i < $this->columnCount(); $i++) {
            $meta = $this->getColumnMeta($i);
            if ($meta === false) {
                continue;
            }
            $type = strtolower((string) ($meta['sqlsrv:decl_type'] ?? $meta['oci:decl_type'] ?? ''));
            $converter = match (true) {
                str_starts_with($type, 'bigint') => self::integer(...),
                $type === 'number' => self::number(...),
                $type === 'clob', $type === 'nclob' => self::text(...),
                default => null,
            };
            if ($converter !== null) {
                $this->converters[$i] = [isset($meta['oci:decl_type']) ? strtolower($meta['name']) : $meta['name'], $converter];
            }
        }

        return $this->converters;
    }

    private static function integer(mixed $value): int
    {
        return (int) $value;
    }

    /** 18 位以内的整数读成 int，其余保留文本，不经过浮点。 */
    public static function number(mixed $value): mixed
    {
        return match (true) {
            !is_string($value) => $value,
            preg_match('/^-?\d{1,18}\z/', $value) === 1 => (int) $value,
            default => (string) preg_replace('/^(-?)\./', '${1}0.', $value),
        };
    }

    private static function text(mixed $value): mixed
    {
        return is_resource($value) ? stream_get_contents($value) : $value;
    }
}
