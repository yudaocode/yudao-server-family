<?php

declare(strict_types=1);

namespace app\infra\codegen\engine;

use app\infra\codegen\CodegenNaming;
use app\infra\codegen\CodegenTableDO;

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
    public bool $saveHasLongList = false;
    public bool $saveHasTime = false;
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
        $this->namespace = 'app\\' . $table->moduleName . '\\' . $table->businessName;
        $this->dir = 'php/app/' . $table->moduleName . '/' . $table->businessName . '/';
        $this->tableLiteral = PhpColumn::literal($table->tableName);
        $this->pkColumnLiteral = PhpColumn::literal($pkColumn);
        $this->pkKeyLiteral = PhpColumn::literal($ctx->primaryColumn === null ? 'id' : $ctx->primaryColumn->javaField);
        $this->classComment = PhpColumn::comment($table->classComment);
        $this->tableName = PhpColumn::comment($table->tableName);
        $this->notExistsLiteral = PhpColumn::literal($table->classComment . '不存在');
        $this->errorMethod = CodegenNaming::lowerFirst($name) . 'NotExists';
        $this->adminScene = $table->scene !== CodegenTableDO::SCENE_APP;
        $routes = [
            ['post', '/create', 'create' . $name, 'create'],
            ['put', '/update', 'update' . $name, 'update'],
            ['delete', '/delete', 'delete' . $name, 'delete'],
            ['delete', '/delete-list', 'delete' . $name . 'List', 'delete'],
            ['get', '/get', 'get' . $name, 'query'],
            ['get', '/page', 'get' . $name . 'Page', 'query'],
        ];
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
            } elseif ($php->kind === 'decimal' && $column->listOperationResult) {
                $this->respHasDecimal = true;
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
            } elseif ($php->kind === 'time') {
                $this->saveHasTime = true;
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
