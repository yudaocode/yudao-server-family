<?php

declare(strict_types=1);

namespace app\system\permission;

/**
 * system_menu 的一行。visible、keep_alive、always_show 是 bit(1)，原生预处理读成整数。
 */
final readonly class MenuDO
{
    public function __construct(
        public int $id,
        public string $name,
        public string $permission,
        public int $type,
        public int $sort,
        public int $parentId,
        public ?string $path,
        public ?string $icon,
        public ?string $component,
        public ?string $componentName,
        public int $status,
        public bool $visible,
        public bool $keepAlive,
        public bool $alwaysShow,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row): self
    {
        return new self(
            (int) $row['id'],
            (string) $row['name'],
            (string) $row['permission'],
            (int) $row['type'],
            (int) $row['sort'],
            (int) $row['parent_id'],
            isset($row['path']) ? (string) $row['path'] : null,
            isset($row['icon']) ? (string) $row['icon'] : null,
            isset($row['component']) ? (string) $row['component'] : null,
            isset($row['component_name']) ? (string) $row['component_name'] : null,
            (int) $row['status'],
            self::bit($row['visible']),
            self::bit($row['keep_alive']),
            self::bit($row['always_show']),
        );
    }

    /**
     * bit(1)：原生预处理读成整数，模拟预处理时是单字节字符串，两种都按非零为真。
     */
    public static function bit(mixed $value): bool
    {
        if (is_string($value) && strlen($value) === 1 && !ctype_digit($value)) {
            return ord($value) !== 0;
        }

        return (int) $value !== 0;
    }
}
