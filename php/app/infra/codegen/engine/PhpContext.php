<?php

declare(strict_types=1);

namespace app\infra\codegen\engine;

use app\infra\codegen\meta\CodegenNaming;
use app\infra\enums\CodegenScene;

/**
 * PHP 后端模板的类级信息（同 Go `goContext`）：生成到 `php/app/{模块}/{业务}/`，命名空间 `app\{模块}\{业务}`，
 * 写法照本仓库 PHP 的 Controller、Service、Repository、DO、VO 分层（如 system/notice）。生成的表按 BaseDO 加租户隔离。
 */
final class PhpContext
{
    public readonly string $namespace;
    public readonly string $dir;
    public readonly string $tableLiteral;
    public readonly string $pkColumnLiteral;
    public readonly string $pkKeyLiteral;
    public readonly string $classComment;
    public readonly string $tableName;
    public readonly string $notExistsLiteral;
    public readonly string $errorMethod;
    public readonly bool $adminScene;
    public readonly string $routeLines;
    public readonly string $excelFile;
    public bool $excelHasDict = false;
    public bool $excelHasPlain = false;

    /** @var list<string> */
    public array $excelHeaders = [];

    /** @var list<string> */
    public array $excelCells = [];

    /** 类名首字母小写，用于变量名（如主表 Service 里子表的 Repository 属性） */
    public readonly string $var;

    /** 子表（MASTER_ERP 一对一）：「已存在」的错误码方法与文案 */
    public readonly string $existsMethod;
    public readonly string $existsLiteral;

    /** 子表：关联字段的列名、请求体键名，接口参数的 PHP 类型与 Params 取值方法 */
    public string $joinColumnLiteral = '';
    public string $joinKeyLiteral = '';
    public string $joinType = 'int';
    public string $joinParam = 'requiredLong';

    /** @var list<GenColumn> DO 的业务字段（不含主键与 BaseDO 字段） */
    public array $modelColumns = [];

    /** @var list<GenColumn> SaveReqVO 的字段（不含主键） */
    public array $saveColumns = [];

    /** @var list<GenColumn> RespVO 的字段 */
    public array $respColumns = [];

    /** @var list<GenColumn> PageReqVO 的查询字段 */
    public array $pageColumns = [];

    /** @var list<GenColumn> */
    public array $modelCollections = [];

    /** @var list<GenColumn> */
    public array $saveCollections = [];

    /** @var list<GenColumn> */
    public array $pageTimeRanges = [];

    public bool $respHasDecimal = false;

    /** 子表的响应是整个 DO（含不在列表里展示的小数字段） */
    public bool $modelHasDecimal = false;
    public bool $saveHasLongList = false;
    public bool $modelHasDate = false;
    public bool $saveHasDate = false;
    public bool $pageHasDate = false;

    public function __construct(
        GenContext $ctx,
        public readonly string $name,
        public readonly string $pkProp,
        string $pkColumn,
    ) {
        $table = $ctx->table;
        // 子表生成在主表的目录与命名空间下（Java 的 dal/dataobject/${table.businessName}/）
        $home = $ctx->master === null ? $table : $ctx->master->table;
        $this->namespace = 'app\\' . $home->moduleName . '\\' . $home->businessName;
        $this->dir = 'php/app/' . $home->moduleName . '/' . $home->businessName . '/';
        $this->tableLiteral = PhpColumn::literal($table->tableName);
        $this->pkColumnLiteral = PhpColumn::literal($pkColumn);
        $this->pkKeyLiteral = PhpColumn::literal($ctx->primaryColumn === null ? 'id' : $ctx->primaryColumn->javaField);
        $this->classComment = PhpColumn::comment($table->classComment);
        $this->excelFile = PhpColumn::literal($table->classComment . '.xls');
        $this->tableName = PhpColumn::comment($table->tableName);
        $this->notExistsLiteral = PhpColumn::literal($table->classComment . '不存在');
        $this->existsLiteral = PhpColumn::literal($table->classComment . '已存在');
        $this->var = CodegenNaming::lowerFirst($name);
        $this->errorMethod = CodegenNaming::lowerFirst($name) . 'NotExists';
        $this->existsMethod = CodegenNaming::lowerFirst($name) . 'Exists';
        $this->adminScene = $home->scene !== CodegenScene::APP;
        if ($ctx->joinColumn !== null) {
            $this->joinColumnLiteral = PhpColumn::literal($ctx->joinColumn->columnName);
            $this->joinKeyLiteral = PhpColumn::literal($ctx->joinColumn->javaField);
            [$this->joinType, $this->joinParam] = match (PhpColumn::kindOf($ctx->joinColumn->javaType)) {
                'long' => ['int', 'requiredLong'],
                'int' => ['int', 'requiredInt'],
                // 主表编号是整数：Service 按主表编号查询、写入时传 int，接口参数按 Java 的字段类型传文本
                default => ['int|string', 'requiredString'],
            };
        }
        $routes = [
            ['post', '/create', 'create' . $name, 'create'],
            ['put', '/update', 'update' . $name, 'update'],
            ['delete', '/delete', 'delete' . $name, 'delete'],
            ...($ctx->isTree() ? [] : [['delete', '/delete-list', 'delete' . $name . 'List', 'delete']]),
            ['get', '/get', 'get' . $name, 'query'],
            ['get', '/export-excel', 'export' . $name . 'Excel', 'export'],
            $ctx->isTree() ? ['get', '/list', 'get' . $name . 'List', 'query'] : ['get', '/page', 'get' . $name . 'Page', 'query'],
        ];
        // 子表的接口（controller.vm 的主子表部分）：ERP 模式单独分页与增删改，其它模式按关联字段查询
        foreach ($ctx->subs as $sub) {
            $prefix = '/' . $sub->simpleClassNameStrikeCase;
            $subName = $sub->php->name;
            if ($ctx->isErp()) {
                $routes[] = ['get', $prefix . '/page', 'get' . $subName . 'Page', 'query'];
                $routes[] = ['post', $prefix . '/create', 'create' . $subName, 'create'];
                $routes[] = ['put', $prefix . '/update', 'update' . $subName, 'update'];
                $routes[] = ['delete', $prefix . '/delete', 'delete' . $subName, 'delete'];
                $routes[] = ['delete', $prefix . '/delete-list', 'delete' . $subName . 'List', 'delete'];
                $routes[] = ['get', $prefix . '/get', 'get' . $subName, 'query'];
            } elseif ($sub->many) {
                $routes[] = ['get', $prefix . '/list-by-' . $sub->joinStrikeCase, 'get' . $subName . 'ListBy' . $sub->joinName, 'query'];
            } else {
                $routes[] = ['get', $prefix . '/get-by-' . $sub->joinStrikeCase, 'get' . $subName . 'By' . $sub->joinName, 'query'];
            }
        }
        $lines = [];
        foreach ($routes as [$verb, $path, $action, $op]) {
            // 管理后台按权限码；用户 App 只要求登录（Java app 控制器不带 @PreAuthorize）
            $access = $this->adminScene
                ? 'Access::permission(' . PhpColumn::literal($ctx->permissionPrefix . ':' . $op) . ')'
                : 'Access::authenticated()';
            $lines[] = '        $routes->' . $verb . '(' . PhpColumn::literal($ctx->baseUrl . $path) . ', [' . $name
                . 'Controller::class, ' . PhpColumn::literal($action) . '], ' . $access . ');';
        }
        $this->routeLines = implode("\n", $lines);
    }

    public function addResponse(GenColumn $column, PhpColumn $php): void
    {
        $this->respColumns[] = $column;
        $this->excelHeaders[] = PhpColumn::literal($column->columnComment);
        $this->excelHasDict = $this->excelHasDict || $column->dictType !== '';
        $this->excelHasPlain = $this->excelHasPlain || $column->dictType === '';
        $this->excelCells[] = $php->excelCell($column->dictType);
    }

    /**
     * 新增、修改接口的 RequestVO 标注：SaveReqVO 的构造参数都可空，必填字段在这里列出。
     */
    public function requestVO(): string
    {
        $required = [];
        foreach ($this->saveColumns as $column) {
            if ($column->php !== null && $column->php->rule !== '') {
                $required[] = $column->php->keyLiteral;
            }
        }

        return '#[RequestVO(' . $this->name . 'SaveReqVO::class' . ($required ? ', required: [' . implode(', ', $required) . ']' : '') . ')]';
    }

    /** 子表接口的关联字段参数标注。 */
    public function joinParameter(): string
    {
        return '#[OA\\Parameter(name: ' . $this->joinKeyLiteral . ", in: 'query', required: true, schema: new OA\\Schema(type: '"
            . ($this->joinType === 'int' ? 'integer' : 'string') . "'))]";
    }

    /**
     * 按各组字段算出模板里的条件导入与 PHPDoc。
     */
    public function summarize(): void
    {
        foreach ($this->modelColumns as $column) {
            $php = $column->php;
            if ($php === null) {
                continue;
            }
            if ($php->collection) {
                $this->modelCollections[] = $column;
            } elseif ($php->kind === 'decimal') {
                $this->modelHasDecimal = true;
                $this->respHasDecimal = $this->respHasDecimal || $column->listOperationResult;
            } elseif ($php->kind === 'date') {
                $this->modelHasDate = true;
            }
        }
        foreach ($this->saveColumns as $column) {
            $php = $column->php;
            if ($php === null) {
                continue;
            }
            if ($php->collection) {
                $this->saveCollections[] = $column;
                $this->saveHasLongList = $this->saveHasLongList || $php->kind !== 'string';
            } elseif ($php->kind === 'date') {
                $this->saveHasDate = true;
            }
        }
        foreach ($this->pageColumns as $column) {
            if ($column->php !== null && $column->php->queryDocType !== '') {
                $this->pageTimeRanges[] = $column;
            }
            if ($column->php !== null && str_contains($column->php->queryType . $column->php->queryDocType, 'LocalDate')) {
                $this->pageHasDate = true;
            }
        }
    }
}
