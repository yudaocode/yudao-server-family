<?php

declare(strict_types=1);

namespace app\system\permission\menu;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;
use app\system\enums\MenuType;

/**
 * Java MenuSaveVO（创建、修改共用）。
 */
final readonly class MenuSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'name' => 'string',
        'permission' => 'string',
        'type' => 'int',
        'sort' => 'int',
        'parentId' => 'long',
        'path' => 'string',
        'icon' => 'string',
        'component' => 'string',
        'componentName' => 'string',
        'status' => 'int',
        'visible' => 'bool',
        'keepAlive' => 'bool',
        'alwaysShow' => 'bool',
    ];

    public function __construct(
        public ?int $id,
        public string $name,
        public ?string $permission,
        public int $type,
        public int $sort,
        public int $parentId,
        public ?string $path,
        public ?string $icon,
        public ?string $component,
        public ?string $componentName,
        public int $status,
        public ?bool $visible,
        public ?bool $keepAlive,
        public ?bool $alwaysShow,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'name' => [
                Validation::notBlank('菜单名称不能为空'),
                Validation::length(0, 50, '菜单名称长度不能超过50个字符'),
            ],
            'permission' => [Validation::length(0, 100, '个数必须在0和100之间')],
            'type' => [Validation::notNull('菜单类型不能为空')],
            'sort' => [Validation::notNull('显示顺序不能为空')],
            'parentId' => [Validation::notNull('父菜单 ID 不能为空')],
            'path' => [Validation::length(0, 200, '路由地址不能超过200个字符')],
            'component' => [Validation::length(0, 200, '组件路径不能超过255个字符')],
            'status' => [Validation::notNull('状态不能为空')],
        ]);

        return new self(
            $data['id'],
            (string) $data['name'],
            $data['permission'],
            (int) $data['type'],
            (int) $data['sort'],
            (int) $data['parentId'],
            $data['path'],
            $data['icon'],
            $data['component'],
            $data['componentName'],
            (int) $data['status'],
            $data['visible'],
            $data['keepAlive'],
            $data['alwaysShow'],
        );
    }

    /**
     * MenuServiceImpl#initMenuProperty：按钮的组件、组件名、图标、路由地址置空串。
     */
    public function withMenuProperty(): self
    {
        if ($this->type !== MenuType::BUTTON) {
            return $this;
        }

        return new self(
            $this->id,
            $this->name,
            $this->permission,
            $this->type,
            $this->sort,
            $this->parentId,
            '',
            '',
            '',
            '',
            $this->status,
            $this->visible,
            $this->keepAlive,
            $this->alwaysShow,
        );
    }

    /**
     * 写入的列：null 的字段不写（MyBatis-Plus 默认 NOT_NULL 策略），按钮的四个属性已置空串。
     *
     * @return array<string, mixed>
     */
    public function columns(): array
    {
        return [
            'name' => $this->name,
            'permission' => $this->permission,
            'type' => $this->type,
            'sort' => $this->sort,
            'parent_id' => $this->parentId,
            'path' => $this->path,
            'icon' => $this->icon,
            'component' => $this->component,
            'component_name' => $this->componentName,
            'status' => $this->status,
            'visible' => $this->visible,
            'keep_alive' => $this->keepAlive,
            'always_show' => $this->alwaysShow,
        ];
    }
}
