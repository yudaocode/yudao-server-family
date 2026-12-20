<?php

declare(strict_types=1);

namespace app\infra\codegen\engine;

use app\infra\codegen\CodegenBuilder;
use app\infra\codegen\CodegenColumnDO;
use app\infra\codegen\CodegenTableDO;
use app\infra\codegen\meta\CodegenNaming;

/**
 * 模板上下文，对应 Java CodegenEngine#initBindingMap 用到的变量（单表、子表单独生成；同 Go `genContext`），加上 PHP
 * 后端模板用的 php。
 */
final class GenContext
{
    /** @var list<GenColumn> */
    public array $columns = [];

    public ?GenColumn $primaryColumn = null;

    public string $simpleClassName;
    public string $simpleClassNameUnderlineCase;
    public string $classNameVar;
    public string $simpleClassNameStrikeCase;
    public string $permissionPrefix;
    public string $baseUrl;

    /** sql 里的 ${table.parentMenuId}：为 null 时 Velocity 原样输出引用文本。 */
    public string $parentMenuId;

    /** @var list<GenFunction> */
    public array $functions = [];

    public PhpContext $php;

    /**
     * @param list<CodegenColumnDO> $columns
     */
    public function __construct(
        public readonly string $dbType,
        public readonly CodegenTableDO $table,
        array $columns,
    ) {
        $this->parentMenuId = $table->parentMenuId === null ? '${table.parentMenuId}' : (string) $table->parentMenuId;
        foreach ($columns as $column) {
            $genColumn = new GenColumn($column);
            if ($genColumn->javaField === '' && $genColumn->usesAttrName()) {
                throw new \RuntimeException('字段 ' . $column->columnName . ' 的 Java 属性名为空，无法生成代码');
            }
            $this->columns[] = $genColumn;
            if ($this->primaryColumn === null && $genColumn->primaryKey) {
                $this->primaryColumn = $genColumn;
            }
        }
        // 去掉指定前缀，将 TestDictType 转换成 DictType（类名与模块名相同时保留）
        $this->simpleClassName = CodegenNaming::equalsIgnoreCase($table->className, $table->moduleName)
            ? $table->className
            : CodegenNaming::removePrefix($table->className, CodegenNaming::upperFirst($table->moduleName));
        $this->classNameVar = CodegenNaming::lowerFirst($this->simpleClassName);
        $this->simpleClassNameUnderlineCase = CodegenNaming::toUnderlineCase($this->simpleClassName);
        $this->simpleClassNameStrikeCase = CodegenNaming::toSymbolCase($this->simpleClassName, '-');
        $this->permissionPrefix = $table->moduleName . ':' . $this->simpleClassNameStrikeCase;
        $this->baseUrl = '/' . $table->moduleName . '/' . $this->simpleClassNameStrikeCase;
        // sql.vm：importEnable=false 时没有「导入」按钮
        foreach (['查询' => 'query', '创建' => 'create', '更新' => 'update', '删除' => 'delete', '导出' => 'export'] as $name => $op) {
            $this->functions[] = new GenFunction($name, $op, count($this->functions) + 1);
        }
        $this->php = $this->buildPhp();
    }

    /**
     * PHP 后端的类名、命名空间与各组字段：BaseDO 字段与主键在 DO 里固定生成；其余字段按 Java 属性名生成属性，属性名
     * 不是合法标识符（如空串）或与已有属性重名时不生成（同 Go：与固定字段重名、没有主键标记的 id 列）。
     */
    private function buildPhp(): PhpContext
    {
        // 类名去掉模块前缀后可能以数字开头（如 Demo01Contact 在模块 demo 下为 01Contact），加 X 前缀
        $name = $this->simpleClassName !== '' && ctype_digit($this->simpleClassName[0]) ? 'X' . $this->simpleClassName : $this->simpleClassName;
        $pkProp = 'id';
        $pkColumn = 'id';
        if ($this->primaryColumn !== null) {
            $pkColumn = $this->primaryColumn->columnName;
            if (PhpColumn::isIdentifier($this->primaryColumn->javaField)) {
                $pkProp = $this->primaryColumn->javaField;
            }
        }
        $php = new PhpContext($this, $name, $pkProp, $pkColumn);
        $props = [$pkProp => true, 'tenantId' => true, 'creator' => true, 'createTime' => true, 'updater' => true,
            'updateTime' => true, 'deleted' => true];
        foreach ($this->columns as $column) {
            $base = in_array($column->javaField, CodegenBuilder::BASE_DO_FIELDS, true);
            if ($base || $column === $this->primaryColumn) {
                $role = $base ? PhpColumn::ROLE_BASE : PhpColumn::ROLE_PRIMARY;
                $column->php = PhpColumn::of($column, $base ? $column->javaField : $pkProp, $role);
                if ($column->listOperationResult) {
                    $php->respColumns[] = $column;
                }
                if ($column->listOperation) {
                    $php->pageColumns[] = $column;
                }
                continue;
            }
            if (!PhpColumn::isIdentifier($column->javaField) || isset($props[$column->javaField])) {
                continue;
            }
            $props[$column->javaField] = true;
            $column->php = PhpColumn::of($column, $column->javaField, PhpColumn::ROLE_MODEL);
            $php->modelColumns[] = $column;
            if ($column->createOperation || $column->updateOperation) {
                $php->saveColumns[] = $column;
            }
            if ($column->listOperationResult) {
                $php->respColumns[] = $column;
            }
            if ($column->listOperation) {
                $php->pageColumns[] = $column;
            }
        }
        $php->summarize();

        return $php;
    }
}
