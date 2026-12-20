<?php

declare(strict_types=1);

namespace app\infra\codegen\engine;

use app\infra\codegen\CodegenColumnDO;
use app\infra\enums\CodegenTemplateType;

/**
 * 模板里的一个字段，以及 Velocity 模板借助 CodegenHelper 计算的派生值（同 Go `genColumn`）。php 是 PHP 后端模板用的
 * 写法，由 GenContext 按主键、BaseDO 字段与重名情况补上，不生成到 PHP 后端的字段为 null。
 */
final class GenColumn
{
    public readonly int $id;
    public readonly string $columnName;
    public readonly string $columnComment;
    public readonly string $javaType;
    public readonly string $javaField;
    public readonly string $dictType;
    public readonly string $htmlType;
    public readonly string $listOperationCondition;
    public readonly bool $primaryKey;
    public readonly bool $nullable;
    public readonly bool $createOperation;
    public readonly bool $updateOperation;
    public readonly bool $listOperation;
    public readonly bool $listOperationResult;

    public readonly bool $isCollection;
    public readonly bool $isLongCollection;
    public readonly bool $isCollectionFormColumn;
    public readonly string $collectionTsType;
    public readonly string $dictMethod;
    public readonly string $dictTypeUpper;
    public readonly string $javaTypeLower;
    public readonly bool $optionalInTs;

    public ?PhpColumn $php = null;

    public function __construct(CodegenColumnDO $column)
    {
        $this->id = $column->id;
        $this->columnName = $column->columnName;
        $this->columnComment = $column->columnComment;
        $this->javaType = $column->javaType;
        $this->javaField = $column->javaField;
        $this->dictType = $column->dictType ?? '';
        $this->htmlType = $column->htmlType;
        $this->listOperationCondition = $column->listOperationCondition;
        $this->primaryKey = $column->primaryKey;
        $this->nullable = $column->nullable;
        $this->createOperation = $column->createOperation;
        $this->updateOperation = $column->updateOperation;
        $this->listOperation = $column->listOperation;
        $this->listOperationResult = $column->listOperationResult;
        // CodegenHelper#isCollection、isLongCollection、getCollectionTsType
        $this->isCollection = $this->htmlType === 'checkbox' && in_array($this->javaType, ['String', 'Integer', 'Long'], true);
        $this->isLongCollection = $this->isCollection && $this->javaType === 'Long';
        $this->isCollectionFormColumn = $this->isCollection && ($this->createOperation || $this->updateOperation);
        $this->collectionTsType = match (true) {
            $this->javaType === 'String' => 'string[]',
            $this->isLongCollection => '(number | string)[]',
            default => 'number[]',
        };
        // 模板里计算 $dictMethod 的分支
        $this->dictMethod = match (true) {
            $this->isLongCollection => 'getStrDictOptions',
            in_array($this->javaType, ['Integer', 'Long', 'Byte', 'Short'], true) => 'getIntDictOptions',
            $this->javaType === 'String' => 'getStrDictOptions',
            $this->javaType === 'Boolean' => 'getBoolDictOptions',
            default => 'getDictOptions',
        };
        $this->dictTypeUpper = strtoupper($this->dictType);
        $this->javaTypeLower = strtolower($this->javaType);
        $this->optionalInTs = $this->updateOperation && !$this->primaryKey && !$this->nullable;
    }

    /**
     * Vue 模板对列表查询、列表展示与表单字段计算 `$javaField.substring(0,1)`，字段名为空串时 Java 抛
     * StringIndexOutOfBoundsException（Velocity MethodInvocationException），整次生成失败。
     */
    public function usesAttrName(): bool
    {
        return $this->listOperation || $this->listOperationResult || $this->createOperation || $this->updateOperation;
    }

    /**
     * 子表字段：表单组件（form_sub_*）对新增、修改字段计算 `$javaField.substring(0,1)`，MASTER_ERP、MASTER_INNER 的列表组件
     * （list_sub_*）对列表展示字段计算；MASTER_NORMAL 没有子表的列表组件。
     */
    public function usesSubAttrName(int $masterTemplateType): bool
    {
        return $this->createOperation || $this->updateOperation
            || ($this->listOperationResult && $masterTemplateType !== CodegenTemplateType::MASTER_NORMAL);
    }
}
