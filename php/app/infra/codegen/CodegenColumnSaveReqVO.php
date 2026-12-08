<?php

declare(strict_types=1);

namespace app\infra\codegen;

use app\framework\web\Validation;

final readonly class CodegenColumnSaveReqVO
{
    public const array TYPES = [
        'id' => 'long',
        'tableId' => 'long',
        'columnName' => 'string',
        'dataType' => 'string',
        'columnComment' => 'string',
        'nullable' => 'bool',
        'primaryKey' => 'bool',
        'ordinalPosition' => 'int',
        'javaType' => 'string',
        'javaField' => 'string',
        'dictType' => 'string',
        'example' => 'string',
        'createOperation' => 'bool',
        'updateOperation' => 'bool',
        'listOperation' => 'bool',
        'listOperationCondition' => 'string',
        'listOperationResult' => 'bool',
        'htmlType' => 'string',
    ];

    /** updateById 写的列：tableId 照写（不校验字段是否属于该表）。 */
    private const array COLUMNS = [
        'tableId' => 'table_id', 'columnName' => 'column_name', 'dataType' => 'data_type',
        'columnComment' => 'column_comment', 'nullable' => 'nullable', 'primaryKey' => 'primary_key',
        'ordinalPosition' => 'ordinal_position', 'javaType' => 'java_type', 'javaField' => 'java_field',
        'dictType' => 'dict_type', 'example' => 'example', 'createOperation' => 'create_operation',
        'updateOperation' => 'update_operation', 'listOperation' => 'list_operation',
        'listOperationCondition' => 'list_operation_condition', 'listOperationResult' => 'list_operation_result',
        'htmlType' => 'html_type',
    ];

    /**
     * @param array<string, mixed> $data 按 TYPES 转换后的字段
     */
    public function __construct(public array $data) {}

    public function id(): ?int
    {
        $value = $this->data['id'] ?? null;

        return is_int($value) ? $value : null;
    }

    public function validate(): void
    {
        Validation::check($this->data, [
            'tableId' => [Validation::notNull('表编号不能为空')],
            'columnName' => [Validation::notNull('字段名不能为空')],
            'dataType' => [Validation::notNull('字段类型不能为空')],
            'columnComment' => [Validation::notNull('字段描述不能为空')],
            'nullable' => [Validation::notNull('是否允许为空不能为空')],
            'primaryKey' => [Validation::notNull('是否主键不能为空')],
            'ordinalPosition' => [Validation::notNull('排序不能为空')],
            'javaType' => [Validation::notNull('Java 属性类型不能为空')],
            'javaField' => [Validation::notNull('Java 属性名不能为空')],
            'createOperation' => [Validation::notNull('是否为 Create 创建操作的字段不能为空')],
            'updateOperation' => [Validation::notNull('是否为 Update 更新操作的字段不能为空')],
            'listOperation' => [Validation::notNull('是否为 List 查询操作的字段不能为空')],
            'listOperationCondition' => [Validation::notNull('List 查询操作的条件类型不能为空')],
            'listOperationResult' => [Validation::notNull('是否为 List 查询操作的返回字段不能为空')],
            'htmlType' => [Validation::notNull('显示类型不能为空')],
        ]);
    }

    /**
     * updateById（NOT_NULL 策略）：dictType、example 为 null 时不更新。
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
