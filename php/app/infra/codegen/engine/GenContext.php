<?php

declare(strict_types=1);

namespace app\infra\codegen\engine;

use app\infra\codegen\CodegenBuilder;
use app\infra\codegen\CodegenColumnDO;
use app\infra\codegen\CodegenTableDO;
use app\infra\codegen\meta\CodegenNaming;
use app\infra\enums\CodegenTemplateType;

/**
 * 模板上下文，对应 Java CodegenEngine#initBindingMap 用到的变量（单表、子表单独生成；同 Go `genContext`），加上 PHP
 * 后端模板用的 php。
 *
 * 主子表时 subs 是各子表的上下文（按传入顺序，即子表编号升序），对应 initBindingMap 的 subTables、subColumnsList、
 * subPrimaryColumns、subJoinColumns、subJoinColumn_strikeCases、subSimpleClassNames、subClassNameVars、
 * subSimpleClassName_strikeCases：子表上下文的 master 指向主表，simpleClassName 等按子表规则计算（只去掉模块名前缀），
 * PHP 代码生成在主表的目录与命名空间下。
 */
final class GenContext
{
    /** @var list<GenColumn> */
    public array $columns = [];

    public ?GenColumn $primaryColumn = null;

    public ?GenColumn $treeParentColumn = null;
    public ?GenColumn $treeNameColumn = null;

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

    /** @var list<GenContext> 主子表的各子表 */
    public array $subs = [];

    /** 子表：与主表关联的字段（subJoinColumns） */
    public ?GenColumn $joinColumn = null;

    /** 子表：关联字段的 strike case（subJoinColumn_strikeCases） */
    public string $joinStrikeCase = '';

    /** 子表：关联字段首字母大写（模板里的 SubJoinColumnName） */
    public string $joinName = '';

    /** 子表：是否一对多（subJoinMany，null 按 false） */
    public bool $many = false;

    /** 子表：主表 SaveReqVO、TS 接口里的属性名（一对多时加 s） */
    public string $fieldName = '';

    /** fieldName 的 PHP 字符串字面量 */
    public string $fieldLiteral = '';

    /** 主表 SaveReqVO 里的 PHP 属性名：fieldName 以数字开头（类名去掉模块前缀后如 01ContactItem）时加 x 前缀 */
    public string $fieldProp = '';

    /**
     * @param list<CodegenColumnDO> $columns
     * @param list<CodegenTableDO> $subTables
     * @param list<list<CodegenColumnDO>> $subColumnsList
     */
    public function __construct(
        public readonly string $dbType,
        public readonly CodegenTableDO $table,
        array $columns,
        array $subTables = [],
        array $subColumnsList = [],
        public readonly ?GenContext $master = null,
    ) {
        $this->parentMenuId = $table->parentMenuId === null ? '${table.parentMenuId}' : (string) $table->parentMenuId;
        foreach ($columns as $column) {
            $genColumn = new GenColumn($column);
            if ($genColumn->javaField === '' && ($master === null ? $genColumn->usesAttrName() : $genColumn->usesSubAttrName($master->table->templateType))) {
                throw new \RuntimeException('字段 ' . $column->columnName . ' 的 Java 属性名为空，无法生成代码');
            }
            $this->columns[] = $genColumn;
            if ($this->primaryColumn === null && $genColumn->primaryKey) {
                $this->primaryColumn = $genColumn;
            }
        }
        if ($this->isTree()) {
            foreach ($this->columns as $column) {
                if ($column->id === $table->treeParentColumnId) {
                    $this->treeParentColumn = $column;
                }
                if ($column->id === $table->treeNameColumnId) {
                    $this->treeNameColumn = $column;
                }
            }
            if ($this->treeParentColumn === null || $this->treeNameColumn === null) {
                throw new \RuntimeException('树表的父编号或名称字段不存在');
            }
        }
        if ($master === null) {
            // 去掉指定前缀，将 TestDictType 转换成 DictType（类名与模块名相同时保留）
            $this->simpleClassName = CodegenNaming::equalsIgnoreCase($table->className, $table->moduleName)
                ? $table->className
                : CodegenNaming::removePrefix($table->className, CodegenNaming::upperFirst($table->moduleName));
        } else {
            // 子表只去掉模块名前缀（initBindingMap 的 subSimpleClassNames）
            $this->simpleClassName = CodegenNaming::removePrefix($table->className, CodegenNaming::upperFirst($table->moduleName));
            $this->initJoin();
        }
        $this->classNameVar = CodegenNaming::lowerFirst($this->simpleClassName);
        $this->simpleClassNameUnderlineCase = CodegenNaming::toUnderlineCase($this->simpleClassName);
        $this->simpleClassNameStrikeCase = CodegenNaming::toSymbolCase($this->simpleClassName, '-');
        $this->fieldName = $this->classNameVar . ($this->many ? 's' : '');
        $this->fieldLiteral = PhpColumn::literal($this->fieldName);
        $this->fieldProp = PhpColumn::isIdentifier($this->fieldName) ? $this->fieldName : 'x' . $this->fieldName;
        $this->permissionPrefix = $table->moduleName . ':' . $this->simpleClassNameStrikeCase;
        $this->baseUrl = '/' . $table->moduleName . '/' . $this->simpleClassNameStrikeCase;
        if ($master !== null) {
            // 子表的接口挂在主表的 Controller 下，用主表的权限
            $this->permissionPrefix = $master->permissionPrefix;
            $this->baseUrl = $master->baseUrl . '/' . $this->simpleClassNameStrikeCase;
        }
        foreach ($subTables as $i => $subTable) {
            $this->subs[] = new self($dbType, $subTable, $subColumnsList[$i] ?? [], master: $this);
        }
        // sql.vm：importEnable=false 时没有「导入」按钮
        foreach (['查询' => 'query', '创建' => 'create', '更新' => 'update', '删除' => 'delete', '导出' => 'export'] as $name => $op) {
            $this->functions[] = new GenFunction($name, $op, count($this->functions) + 1);
        }
        $this->php = $this->buildPhp();
    }

    /**
     * 主表模板（MASTER_NORMAL、MASTER_ERP、MASTER_INNER）。
     */
    public function isMaster(): bool
    {
        return in_array($this->table->templateType, [CodegenTemplateType::MASTER_NORMAL, CodegenTemplateType::MASTER_ERP,
            CodegenTemplateType::MASTER_INNER], true);
    }

    /**
     * 主表是 ERP 模式：子表单独分页与增删改，主表的新增、修改不带子表。
     */
    public function isErp(): bool
    {
        return $this->table->templateType === CodegenTemplateType::MASTER_ERP;
    }

    public function isTree(): bool
    {
        return $this->table->templateType === CodegenTemplateType::TREE;
    }

    public function isNormal(): bool
    {
        return $this->table->templateType === CodegenTemplateType::MASTER_NORMAL;
    }

    public function isInner(): bool
    {
        return $this->table->templateType === CodegenTemplateType::MASTER_INNER;
    }

    /**
     * 主表的新增、修改带上子表（MASTER_NORMAL、MASTER_INNER），模板里的 `templateType == 10 || templateType == 12`。
     */
    public function mergesSubs(): bool
    {
        return in_array($this->table->templateType, [CodegenTemplateType::MASTER_NORMAL, CodegenTemplateType::MASTER_INNER], true);
    }

    /**
     * 子表的关联字段（initBindingMap 按 subJoinColumnId 取，找不到时 Java 空指针）。模板对它计算
     * `javaField.substring(0,1)`，属性名为空时 Java 报错。
     */
    private function initJoin(): void
    {
        foreach ($this->columns as $column) {
            if ($column->id === $this->table->subJoinColumnId) {
                $this->joinColumn = $column;
                break;
            }
        }
        if ($this->joinColumn === null) {
            throw new \RuntimeException('子表 ' . $this->table->tableName . ' 的关联字段不存在，无法生成代码');
        }
        if ($this->joinColumn->javaField === '') {
            throw new \RuntimeException('子表 ' . $this->table->tableName . ' 的关联字段的 Java 属性名为空，无法生成代码');
        }
        $this->joinStrikeCase = CodegenNaming::toSymbolCase($this->joinColumn->javaField, '-');
        $this->joinName = CodegenNaming::upperFirst($this->joinColumn->javaField);
        $this->many = $this->table->subJoinMany === true;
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
                $column->php = PhpColumn::of($column, $base ? $column->javaField : $pkProp, $role, $this->isTree());
                if ($column->listOperationResult) {
                    $php->addResponse($column, $column->php);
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
            $column->php = PhpColumn::of($column, $column->javaField, PhpColumn::ROLE_MODEL, $this->isTree());
            $php->modelColumns[] = $column;
            // 子表的请求体按 DO 绑定（Java 的 SubDO），所有字段都可写、不做参数校验
            if ($column->createOperation || $column->updateOperation || $this->master !== null
                || $column === $this->treeParentColumn || $column === $this->treeNameColumn) {
                $php->saveColumns[] = $column;
            }
            if ($column->listOperationResult) {
                $php->addResponse($column, $column->php);
            }
            if ($column->listOperation) {
                $php->pageColumns[] = $column;
            }
        }
        $php->summarize();

        return $php;
    }
}
