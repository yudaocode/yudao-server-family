<?php

declare(strict_types=1);

namespace app\infra\codegen\engine;

use app\infra\codegen\CodegenColumnDO;
use app\infra\codegen\CodegenTableDO;
use app\infra\codegen\meta\CodegenNaming;
use app\infra\enums\CodegenFrontType;
use app\infra\enums\CodegenScene;
use app\infra\enums\CodegenTemplateType;

/**
 * 代码生成引擎，对应 Java CodegenEngine（Velocity 模板；同 Go `engine.go`）。模板是原生 PHP 模板（`templates/`，
 * include 加输出缓冲，变量 `$ctx` 是 GenContext）：只含控制语句的行写在行首，PHP 吃掉 `?>` 后的换行，效果同 Velocity 2
 * 的 lines 模式 space gobbling；以输出结尾的行在末尾补输出一个换行。
 *
 * 支持 Vue3 Element Plus（frontType 20）、Vben2（30）与单表（ONE）、树表（TREE）、子表单独生成（SUB）、主子表的主表（MASTER_NORMAL、MASTER_ERP、
 * MASTER_INNER）模板类型，其它前端按「功能未实现」返回。Java 配置固定为 deleteBatchEnable=true、
 * importEnable=false、unitTestEnable=false、voType=VO（yudao-server 的 application.yaml），模板按这组取值展开。后端生成
 * 本仓库风格的 PHP 代码代替 Java 代码；sql/sql.sql 与 Vue 文件与 Java 逐字节一致（单测对照 Java 实跑的 SHA-256：单表
 * 夹具与 Go 共用，主子表夹具见 master-golden.json 的 source）。
 */
final class CodegenEngine
{
    private const string TEMPLATE_DIR = __DIR__ . '/../templates/';

    /** PHP 后端模板 → 文件名后缀（生成在 php/app/{模块}/{业务}/{类名}{后缀}）。 */
    private const array PHP_TEMPLATES = [
        'php/do.php.tpl' => 'DO.php',
        'php/savereqvo.php.tpl' => 'SaveReqVO.php',
        'php/pagereqvo.php.tpl' => 'PageReqVO.php',
        'php/repository.php.tpl' => 'Repository.php',
        'php/service.php.tpl' => 'Service.php',
        'php/controller.php.tpl' => 'Controller.php',
        'php/routes.php.tpl' => 'Routes.php',
        'php/errorcode.php.tpl' => 'ErrorCode.php',
    ];

    /** 子表的 PHP 后端模板（Java 的 do_sub、mapper_sub，加上按 SubDO 绑定请求体的 SaveReqVO），紧跟主表的同类文件。 */
    private const array PHP_SUB_TEMPLATES = [
        'php/do.php.tpl' => 'DO.php',
        'php/savereqvo.php.tpl' => 'SaveReqVO.php',
        'php/repository.php.tpl' => 'Repository.php',
    ];

    /**
     * 支持的组合：Vue3 Element Plus、Vben2，单表、树表、子表单独生成与主子表的三种主表模板。
     */
    public static function supports(CodegenTableDO $table): bool
    {
        return in_array($table->frontType, [CodegenFrontType::VUE3_ELEMENT_PLUS, CodegenFrontType::VUE3_VBEN2_ANTD_SCHEMA], true)
            && in_array($table->templateType, [CodegenTemplateType::ONE, CodegenTemplateType::TREE, CodegenTemplateType::SUB, CodegenTemplateType::MASTER_NORMAL,
                CodegenTemplateType::MASTER_ERP, CodegenTemplateType::MASTER_INNER], true);
    }

    /**
     * CodegenEngine#execute：先后端（PHP 代替 Java）与 sql/sql.sql，再前端；路径重复时报错（registerGeneratedSource）。
     * 主子表时子表的模板逐个子表生成（generateSubCode）：MASTER_NORMAL、MASTER_INNER 生成子表的表单组件，MASTER_ERP 生成
     * 弹窗表单；MASTER_ERP、MASTER_INNER 再生成子表的列表组件。其它模板类型不使用子表。
     *
     * @param list<CodegenColumnDO> $columns
     * @param list<CodegenTableDO> $subTables 子表，当且仅当主子表时使用
     * @param list<list<CodegenColumnDO>> $subColumnsList 子表的字段
     * @return list<array{0: string, 1: string}> 路径与内容，按生成顺序
     */
    public static function execute(string $dbType, CodegenTableDO $table, array $columns, array $subTables = [], array $subColumnsList = []): array
    {
        if (!self::supports($table)) {
            throw new UnsupportedTemplateException('代码生成只支持 Vue3 Element Plus、Vben2 的单表、树表、子表与主子表模板');
        }
        $master = in_array($table->templateType, [CodegenTemplateType::MASTER_NORMAL, CodegenTemplateType::MASTER_ERP,
            CodegenTemplateType::MASTER_INNER], true);
        $ctx = $master ? new GenContext($dbType, $table, $columns, $subTables, $subColumnsList) : new GenContext($dbType, $table, $columns);
        $templates = [];
        foreach (self::PHP_TEMPLATES as $template => $suffix) {
            if ($ctx->isTree() && $suffix === 'PageReqVO.php') {
                $suffix = 'ListReqVO.php';
            }
            $templates[] = [$template, '', $ctx->php->dir . $ctx->php->name . $suffix, null];
            if (isset(self::PHP_SUB_TEMPLATES[$template])) {
                foreach ($ctx->subs as $sub) {
                    $templates[] = [$template, '', $sub->php->dir . $sub->php->name . $suffix, $sub];
                }
            }
        }
        $templates[] = ['sql/sql.sql.tpl', 'codegen/sql/sql.vm', 'sql/sql.sql', null];
        $root = $table->scene === CodegenScene::APP ? 'yudao-ui-app-' : 'yudao-ui-admin-';
        $vben = $table->frontType === CodegenFrontType::VUE3_VBEN2_ANTD_SCHEMA;
        $root .= $vben ? 'vben/src/' : 'vue3/src/';
        $module = $table->moduleName . '/' . $table->businessName . '/';
        $views = $root . 'views/' . $module;
        $api = $root . 'api/' . $module . 'index.ts';
        if ($vben) {
            $templates[] = ['vben2/data.ts.tpl', 'codegen/vue3_vben/views/data.ts.vm', $views . $ctx->classNameVar . '.data.ts', null];
            $templates[] = ['vben2/index.vue.tpl', 'codegen/vue3_vben/views/index.vue.vm', $views . 'index.vue', null];
            $templates[] = ['vben2/form.vue.tpl', 'codegen/vue3_vben/views/form.vue.vm', $views . $ctx->simpleClassName . 'Modal.vue', null];
            $templates[] = ['vben2/api.ts.tpl', 'codegen/vue3_vben/api/api.ts.vm', $api, null];
        } else {
            $templates[] = ['vue3/index.vue.tpl', 'codegen/vue3/views/index.vue.vm', $views . 'index.vue', null];
            $templates[] = ['vue3/form.vue.tpl', 'codegen/vue3/views/form.vue.vm', $views . $ctx->simpleClassName . 'Form.vue', null];
            $components = 'codegen/vue3/views/components/';
            $form = match ($table->templateType) {
                CodegenTemplateType::MASTER_NORMAL => ['vue3/form_sub_normal.vue.tpl', $components . 'form_sub_normal.vue.vm'],
                CodegenTemplateType::MASTER_INNER => ['vue3/form_sub_normal.vue.tpl', $components . 'form_sub_inner.vue.vm'],
                CodegenTemplateType::MASTER_ERP => ['vue3/form_sub_erp.vue.tpl', $components . 'form_sub_erp.vue.vm'],
                default => null,
            };
            $list = match ($table->templateType) {
                CodegenTemplateType::MASTER_INNER => ['vue3/list_sub.vue.tpl', $components . 'list_sub_inner.vue.vm'],
                CodegenTemplateType::MASTER_ERP => ['vue3/list_sub.vue.tpl', $components . 'list_sub_erp.vue.vm'],
                default => null,
            };
            foreach ([[$form, 'Form.vue'], [$list, 'List.vue']] as [$component, $suffix]) {
                if ($component === null) {
                    continue;
                }
                foreach ($ctx->subs as $sub) {
                    $templates[] = [$component[0], $component[1], $views . 'components/' . $sub->simpleClassName . $suffix, $sub];
                }
            }
            $templates[] = ['vue3/api.ts.tpl', 'codegen/vue3/api/api.ts.vm', $api, null];
        }

        $files = [];
        $seen = [];
        foreach ($templates as [$template, $vmPath, $path, $sub]) {
            $source = $template . ($sub === null ? '' : '[' . $sub->table->tableName . ']');
            if (isset($seen[$path])) {
                throw new \RuntimeException('生成文件路径重复：' . $path . '，来源模板：' . $seen[$path] . '、' . $source);
            }
            $seen[$path] = $source;
            // PHP 后端的子表文件以子表的上下文执行（$ctx->master 是主表），Vue 的子表组件以主表的上下文执行、$sub 是当前子表
            $code = $vmPath === '' && $sub !== null ? self::render($template, $sub, null) : self::render($template, $ctx, $sub);
            if ($vmPath === '') {
                self::checkPhp($path, $code);
            } else {
                $code = self::prettyCode($code, $vmPath);
            }
            $files[] = [$path, $code];
        }

        return $files;
    }

    /**
     * 执行一个模板；模板里的警告（如访问不存在的属性）按异常处理，不产出残缺的代码。Vue 的子表组件另有 $sub（当前子表，
     * 对应 subIndex）。
     */
    private static function render(string $template, GenContext $ctx, ?GenContext $sub): string
    {
        set_error_handler(static function (int $severity, string $message, string $file, int $line): never {
            throw new \ErrorException($message, 0, $severity, $file, $line);
        });
        ob_start();
        try {
            (static function (string $__file, GenContext $ctx, ?GenContext $sub): void {
                include $__file;
            })(self::TEMPLATE_DIR . $template, $ctx, $sub);

            return (string) ob_get_contents();
        } finally {
            ob_end_clean();
            restore_error_handler();
        }
    }

    /**
     * 生成的 PHP 文件必须能通过语法分析（同 Go 对生成代码 gofmt）：类名、命名空间来自表配置，不合法时整次生成失败。
     */
    private static function checkPhp(string $path, string $code): void
    {
        try {
            if (token_get_all($code, TOKEN_PARSE) === []) {
                throw new \RuntimeException('生成的 ' . $path . ' 为空');
            }
        } catch (\ParseError $e) {
            throw new \RuntimeException('生成的 ' . $path . ' 不是合法的 PHP 代码：' . $e->getMessage(), 0, $e);
        }
    }

    /**
     * CodegenEngine#prettyCode：去掉 Vue 里多余的逗号与未使用的导入（vben5、uniapp 模板的分支用不到）。
     */
    public static function prettyCode(string $content, string $vmPath): string
    {
        if (!str_contains($vmPath, 'vben5') && !str_contains($vmPath, 'vue3_admin_uniapp')) {
            $content = (string) preg_replace('/,\r?\n}/', "\n}", $content);
            $content = (string) preg_replace('/,\r?\n  }/', "\n  }", $content);
        }
        if (CodegenNaming::countOf($content, 'dateFormatter') === 1) {
            $content = CodegenNaming::removeLineContains($content, 'dateFormatter');
        }
        if (CodegenNaming::countOf($content, 'this.refs') >= 1) {
            $content = str_replace('this.refs', 'this.$refs', $content);
        }
        foreach (['getIntDictOptions', 'getStrDictOptions', 'getBoolDictOptions'] as $name) {
            if (CodegenNaming::countOf($content, $name) === 1) {
                $content = str_replace($name . ', ', '', $content);
            }
        }
        if (CodegenNaming::countOf($content, 'DICT_TYPE.') === 0) {
            $content = CodegenNaming::removeLineContains($content, 'DICT_TYPE');
        }

        return $content;
    }
}
