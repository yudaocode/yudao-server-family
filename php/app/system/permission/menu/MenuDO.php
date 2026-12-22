<?php

declare(strict_types=1);

namespace app\system\permission\menu;

use app\framework\db\Db;

/**
 * system_menu 的一行（Java MenuDO，@TenantIgnore）。visible、keep_alive、always_show 是 bit(1)。
 */
final readonly class MenuDO
{
    /** MenuDO.ID_ROOT：根菜单的编号。 */
    public const int ID_ROOT = 0;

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
        public ?\DateTimeImmutable $createTime = null,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, ?\DateTimeZone $zone = null): self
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
            $zone === null || !isset($row['create_time']) ? null : Db::parseTime((string) $row['create_time'], $zone),
        );
    }

    /**
     * bit(1)：原生预处理读成整数，模拟预处理时是单字节字符串，两种都按非零为真。
     */
    public static function bit(mixed $value): bool
    {
        return Db::bit($value);
    }

    /**
     * MenuRespVO。
     *
     * @return array{
     *     id: int, name: string, permission: string, type: int, sort: int, parentId: int, path: ?string,
     *     icon: ?string, component: ?string, componentName: ?string, status: int, visible: bool, keepAlive: bool,
     *     alwaysShow: bool, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'name' => $this->name,
            'permission' => $this->permission,
            'type' => $this->type,
            'sort' => $this->sort,
            'parentId' => $this->parentId,
            'path' => $this->path,
            'icon' => $this->icon,
            'component' => $this->component,
            'componentName' => $this->componentName,
            'status' => $this->status,
            'visible' => $this->visible,
            'keepAlive' => $this->keepAlive,
            'alwaysShow' => $this->alwaysShow,
            'createTime' => $this->createTime,
        ];
    }

    /**
     * MenuSimpleRespVO。
     *
     * @return array{id: int, name: string, parentId: int, type: int}
     */
    public function toSimpleRespVO(): array
    {
        return ['id' => $this->id, 'name' => $this->name, 'parentId' => $this->parentId, 'type' => $this->type];
    }
}
