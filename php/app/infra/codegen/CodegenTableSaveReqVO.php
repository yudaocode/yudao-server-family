<?php

declare(strict_types=1);

namespace app\infra\codegen;

use app\framework\web\Validation;
use app\infra\enums\CodegenScene;

final readonly class CodegenTableSaveReqVO
{
    public const array TYPES = [
        'id' => 'long',
        'scene' => 'int',
        'tableName' => 'string',
        'tableComment' => 'string',
        'remark' => 'string',
        'moduleName' => 'string',
        'businessName' => 'string',
        'className' => 'string',
        'classComment' => 'string',
        'author' => 'string',
        'templateType' => 'int',
        'frontType' => 'int',
        'parentMenuId' => 'long',
        'masterTableId' => 'long',
        'subJoinColumnId' => 'long',
        'subJoinMany' => 'bool',
        'treeParentColumnId' => 'long',
        'treeNameColumnId' => 'long',
    ];

    /** updateById 写的列（dataSourceConfigId 不在请求里，不修改）。 */
    private const array COLUMNS = [
        'scene' => 'scene', 'tableName' => 'table_name', 'tableComment' => 'table_comment', 'remark' => 'remark',
        'moduleName' => 'module_name', 'businessName' => 'business_name', 'className' => 'class_name',
        'classComment' => 'class_comment', 'author' => 'author', 'templateType' => 'template_type',
        'frontType' => 'front_type', 'parentMenuId' => 'parent_menu_id', 'masterTableId' => 'master_table_id',
        'subJoinColumnId' => 'sub_join_column_id', 'subJoinMany' => 'sub_join_many',
        'treeParentColumnId' => 'tree_parent_column_id', 'treeNameColumnId' => 'tree_name_column_id',
    ];

    /**
     * @param array<string, mixed> $data 按 TYPES 转换后的字段
     */
    public function __construct(public array $data) {}

    public function long(string $name): ?int
    {
        $value = $this->data[$name] ?? null;

        return is_int($value) ? $value : null;
    }

    /**
     * Bean Validation：各字段的 @NotNull 与 @Pattern，再 @AssertTrue isParentMenuIdValid（管理后台场景必须选上级菜单）。
     * isSubValid、isTreeValid 把 Integer 与枚举对象比较，恒为通过，不校验。
     */
    public function validate(): void
    {
        $lowerName = static fn(string $message): \Closure => Validation::pattern('/^[a-z][a-z0-9]*\z/', $message);
        Validation::check($this->data, [
            'scene' => [Validation::notNull('导入类型不能为空')],
            'tableName' => [Validation::notNull('表名称不能为空')],
            'tableComment' => [Validation::notNull('表描述不能为空')],
            'moduleName' => [Validation::notNull('模块名不能为空'), $lowerName('模块名只能由小写字母和数字组成，且不能以数字开头')],
            'businessName' => [Validation::notNull('业务名不能为空'), $lowerName('业务名只能由小写字母和数字组成，且不能以数字开头')],
            'className' => [
                Validation::notNull('类名称不能为空'),
                Validation::pattern('/^[A-Z][A-Za-z0-9]*\z/', '类名称必须以大写字母开头，且只能由字母和数字组成'),
            ],
            'classComment' => [Validation::notNull('类描述不能为空')],
            'author' => [Validation::notNull('作者不能为空')],
            'templateType' => [Validation::notNull('模板类型不能为空')],
            'frontType' => [Validation::notNull('前端类型不能为空')],
            'parentMenuIdValid' => [Validation::assertTrue(
                static fn(array $d): bool => !($d['scene'] === CodegenScene::ADMIN && $d['parentMenuId'] === null),
                '上级菜单不能为空，请前往 [修改生成配置 -> 生成信息] 界面，设置“上级菜单”字段',
            )],
        ]);
    }

    /**
     * updateById（NOT_NULL 策略）：只更新非 null 的属性。
     *
     * @return array<string, mixed>
     */
    public function values(): array
    {
        $values = [];
        foreach (self::COLUMNS as $field => $column) {
            $value = $this->data[$field] ?? null;
            if ($value !== null) {
                $values[$column] = is_bool($value) ? (int) $value : $value;
            }
        }

        return $values;
    }
}
