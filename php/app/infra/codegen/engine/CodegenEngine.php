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
 * 首版只支持 Vue3 Element Plus（frontType 20）与单表（ONE）、子表单独生成（SUB）两种模板类型，其它组合按「功能未实现」
 * 返回。Java 配置固定为 deleteBatchEnable=true、importEnable=false、unitTestEnable=false、voType=VO（yudao-server
 * 的 application.yaml），模板按这组取值展开。后端生成本仓库风格的 PHP 代码代替 Java 代码；sql/sql.sql 与三个 Vue 文件
 * 与 Java 逐字节一致（单测对照 Java 实跑的 SHA-256，夹具与 Go 共用）。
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

    /**
     * 首版支持的组合：Vue3 Element Plus，单表或子表单独生成。
     */
    public static function supports(CodegenTableDO $table): bool
    {
        return $table->frontType === CodegenFrontType::VUE3_ELEMENT_PLUS
            && in_array($table->templateType, [CodegenTemplateType::ONE, CodegenTemplateType::SUB], true);
    }

    /**
     * CodegenEngine#execute：先后端（PHP 代替 Java）与 sql/sql.sql，再前端；路径重复时报错（registerGeneratedSource）。
     *
     * @param list<CodegenColumnDO> $columns
     * @return list<array{0: string, 1: string}> 路径与内容，按生成顺序
     */
    public static function execute(string $dbType, CodegenTableDO $table, array $columns): array
    {
        if (!self::supports($table)) {
            throw new UnsupportedTemplateException('代码生成首版只支持 Vue3 Element Plus 的单表与子表模板');
        }
        $ctx = new GenContext($dbType, $table, $columns);
        $templates = [];
        foreach (self::PHP_TEMPLATES as $template => $suffix) {
            $templates[] = [$template, '', $ctx->php->dir . $ctx->php->name . $suffix];
        }
        $vue3Root = $table->scene === CodegenScene::APP ? 'yudao-ui-app-vue3/src/' : 'yudao-ui-admin-vue3/src/';
        $views = $vue3Root . 'views/' . $table->moduleName . '/' . $table->businessName . '/';
        $templates[] = ['sql/sql.sql.tpl', 'codegen/sql/sql.vm', 'sql/sql.sql'];
        $templates[] = ['vue3/index.vue.tpl', 'codegen/vue3/views/index.vue.vm', $views . 'index.vue'];
        $templates[] = ['vue3/form.vue.tpl', 'codegen/vue3/views/form.vue.vm', $views . $ctx->simpleClassName . 'Form.vue'];
        $templates[] = ['vue3/api.ts.tpl', 'codegen/vue3/api/api.ts.vm', $vue3Root . 'api/' . $table->moduleName . '/' . $table->businessName . '/index.ts'];

        $files = [];
        $seen = [];
        foreach ($templates as [$template, $vmPath, $path]) {
            if (isset($seen[$path])) {
                throw new \RuntimeException('生成文件路径重复：' . $path . '，来源模板：' . $seen[$path] . '、' . $template);
            }
            $seen[$path] = $template;
            $code = self::render($template, $ctx);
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
     * 执行一个模板；模板里的警告（如访问不存在的属性）按异常处理，不产出残缺的代码。
     */
    private static function render(string $template, GenContext $ctx): string
    {
        set_error_handler(static function (int $severity, string $message, string $file, int $line): never {
            throw new \ErrorException($message, 0, $severity, $file, $line);
        });
        ob_start();
        try {
            (static function (string $__file, GenContext $ctx): void {
                include $__file;
            })(self::TEMPLATE_DIR . $template, $ctx);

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
