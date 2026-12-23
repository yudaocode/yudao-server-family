<?php

declare(strict_types=1);

namespace tests\Unit\infra\codegen;

use app\framework\common\exception\ServiceException;
use app\infra\codegen\CodegenColumnDO;
use app\infra\codegen\CodegenTableDO;
use app\infra\codegen\engine\CodegenEngine;
use PHPUnit\Framework\TestCase;

/**
 * 主子表（MASTER_NORMAL 10、MASTER_ERP 11、MASTER_INNER 12）生成结果对照 Java 实跑：sql/sql.sql 与 Vue3 Element Plus 文件逐字节一致（SHA-256），
 * Java 报错的夹具同样报错。master-fixtures.json 由 fixtures.json 的单表用例拼出（规则见其 source），master-golden.json 来源见其 source。
 */
final class CodegenEngineMasterTest extends TestCase
{
    private const string FIXTURES = __DIR__ . '/../../../fixtures/infra/codegen/';

    /**
     * tests/tools/codegen-check.php 也用这组用例。
     *
     * @return array{0: list<array<string, mixed>>, 1: array<string, array<string, mixed>>}
     */
    public static function load(): array
    {
        $single = json_decode((string) file_get_contents(self::FIXTURES . 'fixtures.json'), true, 512, JSON_THROW_ON_ERROR);
        $master = json_decode((string) file_get_contents(self::FIXTURES . 'master-fixtures.json'), true, 512, JSON_THROW_ON_ERROR);
        $golden = json_decode((string) file_get_contents(self::FIXTURES . 'master-golden.json'), true, 512, JSON_THROW_ON_ERROR);
        self::assertIsArray($single);
        self::assertIsArray($master);
        self::assertIsArray($golden);
        $cases = [];
        foreach ($single['cases'] as $case) {
            $cases[$case['name']] = $case;
        }
        $expanded = array_values(array_map(static fn(array $ref): array => self::expand($ref, $cases), $master['cases']));
        $byName = [];
        foreach ($golden['cases'] as $case) {
            $byName[$case['case']] = $case;
        }
        self::assertCount(count($byName), $expanded);
        self::assertGreaterThanOrEqual(50, count($byName));

        return [$expanded, $byName];
    }

    /**
     * 按 master-fixtures.json 的 source 展开：与生成 Java 基准时的展开规则一致。
     *
     * @param array<string, mixed> $ref
     * @param array<string, array<string, mixed>> $cases
     * @return array<string, mixed>
     */
    private static function expand(array $ref, array $cases): array
    {
        $out = ['name' => $ref['name']];
        [$out['table'], $out['columns']] = self::tableOf($cases[$ref['master']], (int) $ref['templateType'], (string) $cases[$ref['master']]['table']['className'], 9000);
        $out['subTables'] = [];
        foreach ($ref['subs'] as $i => $subRef) {
            [$table, $columns] = self::tableOf($cases[$subRef['case']], 15, (string) $subRef['className'], 9100 + $i);
            $join = null;
            foreach ($columns as $column) {
                if (!$column['primaryKey'] && ($column['javaField'] ?? '') !== '') {
                    $join = $column;
                    break;
                }
            }
            self::assertNotNull($join, (string) $ref['name']);
            $table['masterTableId'] = 9000;
            $table['subJoinColumnId'] = $join['id'];
            $table['subJoinMany'] = $subRef['many'];
            $table['parentMenuId'] = $out['table']['parentMenuId'];
            $out['subTables'][] = ['table' => $table, 'columns' => $columns];
        }
        $blank = $ref['blank'] ?? null;
        if (is_array($blank)) {
            $joinId = $out['subTables'][0]['table']['subJoinColumnId'];
            foreach ($out['subTables'][0]['columns'] as $k => $column) {
                $hit = $blank['pick'] === 'join' ? $column['id'] === $joinId : ($column['id'] !== $joinId && !$column['primaryKey']);
                if ($hit) {
                    $out['subTables'][0]['columns'][$k] = array_merge($column, ['javaField' => ''], $blank['flags']);
                    break;
                }
            }
        }

        return $out;
    }

    /**
     * @param array<string, mixed> $case
     * @return array{0: array<string, mixed>, 1: list<array<string, mixed>>}
     */
    private static function tableOf(array $case, int $templateType, string $className, int $tableId): array
    {
        self::assertIsArray($case['table']);
        self::assertIsArray($case['columns']);
        $table = array_merge($case['table'], ['id' => $tableId, 'templateType' => $templateType, 'className' => $className, 'frontType' => 20]);
        $columns = array_values(array_map(static fn(array $column): array => array_merge($column, ['tableId' => $tableId]), $case['columns']));

        return [$table, $columns];
    }

    /**
     * @param array<string, mixed> $case
     * @return list<array{0: string, 1: string}>
     */
    public static function execute(array $case): array
    {
        $columns = static fn(array $list): array => array_values(array_map(static fn(array $column): CodegenColumnDO => CodegenColumnDO::fromArray($column), $list));
        $subTables = [];
        $subColumnsList = [];
        foreach ($case['subTables'] as $sub) {
            $subTables[] = CodegenTableDO::fromArray($sub['table']);
            $subColumnsList[] = $columns($sub['columns']);
        }

        return CodegenEngine::execute('MYSQL', CodegenTableDO::fromArray($case['table']), $columns($case['columns']), $subTables, $subColumnsList);
    }

    /**
     * @param list<array<string, mixed>> $fixtures
     * @return array<string, string>
     */
    private static function files(array $fixtures, string $name): array
    {
        foreach ($fixtures as $case) {
            if ($case['name'] === $name) {
                $files = [];
                foreach (self::execute($case) as [$path, $code]) {
                    $files[$path] = $code;
                }

                return $files;
            }
        }
        self::fail($name);
    }

    public function testExecuteMatchesJava(): void
    {
        [$fixtures, $golden] = self::load();
        $compared = 0;
        $errors = 0;
        foreach ($fixtures as $case) {
            $name = (string) $case['name'];
            $want = $golden[$name];
            if (($want['error'] ?? false) === true) {
                try {
                    self::execute($case);
                    self::fail($name . '：Java 报错，PHP 没有报错');
                } catch (\RuntimeException $e) {
                    self::assertStringContainsString('Java 属性名为空', $e->getMessage(), $name);
                    $errors++;
                }
                continue;
            }
            $got = [];
            foreach (self::execute($case) as [$path, $code]) {
                if ($path === 'sql/sql.sql' || str_starts_with($path, 'yudao-ui-')) {
                    $got[] = [$path, hash('sha256', $code)];
                }
            }
            self::assertSame($want['files'], $got, $name);
            $compared += count($got);
        }
        self::assertSame(2, $errors);
        self::assertGreaterThanOrEqual(250, $compared);
    }

    public function testPhpFiles(): void
    {
        [$fixtures, $golden] = self::load();
        $count = 0;
        foreach ($fixtures as $case) {
            if (($golden[(string) $case['name']]['error'] ?? false) === true) {
                continue;
            }
            $table = $case['table'];
            $dir = 'php/app/' . $table['moduleName'] . '/' . $table['businessName'] . '/';
            $prefix = $dir . self::phpName($table['className'], $table['moduleName'], true);
            $subs = array_map(static fn(array $sub): string => $dir . self::phpName($sub['table']['className'], $sub['table']['moduleName'], false), $case['subTables']);
            $want = array_merge(
                [$prefix . 'DO.php'],
                array_map(static fn(string $sub): string => $sub . 'DO.php', $subs),
                [$prefix . 'SaveReqVO.php'],
                array_map(static fn(string $sub): string => $sub . 'SaveReqVO.php', $subs),
                [$prefix . 'PageReqVO.php', $prefix . 'Repository.php'],
                array_map(static fn(string $sub): string => $sub . 'Repository.php', $subs),
                [$prefix . 'Service.php', $prefix . 'Controller.php', $prefix . 'Routes.php', $prefix . 'ErrorCode.php'],
            );
            $php = array_values(array_filter(self::execute($case), static fn(array $file): bool => str_ends_with($file[0], '.php')));
            self::assertSame($want, array_column($php, 0), (string) $case['name']);
            foreach ($php as [$path, $code]) {
                self::assertStringStartsWith("<?php\n\ndeclare(strict_types=1);\n\nnamespace app\\" . $table['moduleName'] . '\\' . $table['businessName'] . ";\n", $code);
                self::assertStringNotContainsString("\n\n\n", $code, $path);
                self::assertDoesNotMatchRegularExpression('/[ \t]$/m', $code, $path);
                // 只有主表生成 PageReqVO
                if (str_ends_with($path, 'Repository.php') && $path !== $prefix . 'Repository.php') {
                    self::assertStringNotContainsString('PageReqVO', $code, $path);
                }
                $count++;
            }
        }
        self::assertGreaterThanOrEqual(11 * 49, $count);
    }

    /**
     * PHP 类名：去掉首字母大写的模块名前缀（同 Java removePrefix；主表在类名等于模块名时保留，子表不判断），以数字开头时加 X 前缀。
     */
    private static function phpName(string $className, string $moduleName, bool $master): string
    {
        $prefix = ucfirst($moduleName);
        $name = ($master && strcasecmp($className, $moduleName) === 0) || !str_starts_with($className, $prefix)
            ? $className : substr($className, strlen($prefix));

        return $name !== '' && ctype_digit($name[0]) ? 'X' . $name : $name;
    }

    public function testNormalOutline(): void
    {
        [$fixtures] = self::load();
        $files = self::files($fixtures, 'master-normal');
        $dir = 'php/app/infra/demo01contact/';
        $vue = 'yudao-ui-admin-vue3/src/views/infra/demo01contact/';
        self::assertSame([
            $dir . 'Demo01ContactDO.php', $dir . 'DemoCourseDO.php', $dir . 'InfraDemoGradeDO.php',
            $dir . 'Demo01ContactSaveReqVO.php', $dir . 'DemoCourseSaveReqVO.php', $dir . 'InfraDemoGradeSaveReqVO.php',
            $dir . 'Demo01ContactPageReqVO.php', $dir . 'Demo01ContactRepository.php', $dir . 'DemoCourseRepository.php',
            $dir . 'InfraDemoGradeRepository.php', $dir . 'Demo01ContactService.php', $dir . 'Demo01ContactController.php',
            $dir . 'Demo01ContactRoutes.php', $dir . 'Demo01ContactErrorCode.php', 'sql/sql.sql',
            $vue . 'index.vue', $vue . 'Demo01ContactForm.vue',
            $vue . 'components/DemoCourseForm.vue', $vue . 'components/InfraDemoGradeForm.vue',
            'yudao-ui-admin-vue3/src/api/infra/demo01contact/index.ts',
        ], array_keys($files));
        self::assertStringContainsString(
            "\$routes->get('/infra/demo01-contact/demo-course/list-by-f0-id', [Demo01ContactController::class, 'getDemoCourseListByF0Id'], Access::permission('infra:demo01-contact:query'));",
            $files[$dir . 'Demo01ContactRoutes.php'],
        );
        self::assertStringContainsString(
            "\$routes->get('/infra/demo01-contact/infra-demo-grade/get-by-f0', [Demo01ContactController::class, 'getInfraDemoGradeByF0'], Access::permission('infra:demo01-contact:query'));",
            $files[$dir . 'Demo01ContactRoutes.php'],
        );
        $save = $files[$dir . 'Demo01ContactSaveReqVO.php'];
        self::assertStringContainsString("'demoCourses' => 'raw',", $save);
        self::assertStringContainsString("'infraDemoGrade' => 'raw',", $save);
        self::assertStringContainsString('public ?array $demoCourses,', $save);
        self::assertStringContainsString('public ?InfraDemoGradeSaveReqVO $infraDemoGrade,', $save);
        $service = $files[$dir . 'Demo01ContactService.php'];
        self::assertSame(4, substr_count($service, 'Transactions::run('));
        self::assertStringContainsString('private function updateDemoCourseList(', $service);
        self::assertStringContainsString('private function updateInfraDemoGrade(', $service);
        self::assertStringContainsString("public const string TABLE = 'yudao_demo01_contact';", $files[$dir . 'Demo01ContactDO.php']);
        self::assertStringNotContainsString('demoCourseNotExists', $files[$dir . 'Demo01ContactErrorCode.php']);
    }

    /** 子表列表里的 null 成员绑定时照留：参数校验先报错，查过主表后才由 Service 按系统异常处理。 */
    public function testNullSubMemberDoesNotFailBinding(): void
    {
        [$fixtures] = self::load();
        $files = self::files($fixtures, 'master-normal');
        $dir = 'php/app/infra/demo01contact/';
        foreach (['DemoCourseSaveReqVO.php', 'Demo01ContactSaveReqVO.php'] as $name) {
            $path = (string) tempnam(sys_get_temp_dir(), 'codegen');
            file_put_contents($path, $files[$dir . $name]);
            require $path;
            unlink($path);
        }
        $bind = ['app\infra\demo01contact\Demo01ContactSaveReqVO', 'fromJson'];
        self::assertIsCallable($bind);
        try {
            $bind((object) ['demoCourses' => [null]]);
            self::fail('缺少必填参数');
        } catch (\RuntimeException $e) {
            self::assertInstanceOf(ServiceException::class, $e, $e->getMessage());
            self::assertSame(400, $e->errorCode);
        }
        self::assertSame(2, substr_count($files[$dir . 'Demo01ContactService.php'], "(\$item ?? throw new \\RuntimeException('demoCourses' . ' 里有 null 成员'))->toRow();"));
    }

    public function testSharedPrimaryKeyIsBoundBeforeChildUpdate(): void
    {
        [$fixtures] = self::load();
        $case = $fixtures[0];
        foreach ($case['subTables'] as $i => $sub) {
            $case['subTables'][$i]['table']['subJoinColumnId'] = $sub['columns'][0]['id'];
        }
        $files = self::files([$case], 'master-normal');
        $service = $files['php/app/infra/demo01contact/Demo01ContactService.php'];
        self::assertSame(2, substr_count($service, "\$id = \$row['id'];"));
    }

    public function testErpOutline(): void
    {
        [$fixtures] = self::load();
        $files = self::files($fixtures, 'master-erp');
        $dir = 'php/app/infra/demo01contact/';
        $vue = 'yudao-ui-admin-vue3/src/views/infra/demo01contact/';
        self::assertSame([
            $vue . 'index.vue', $vue . 'Demo01ContactForm.vue',
            $vue . 'components/DemoCourseForm.vue', $vue . 'components/InfraDemoGradeForm.vue',
            $vue . 'components/DemoCourseList.vue', $vue . 'components/InfraDemoGradeList.vue',
            'yudao-ui-admin-vue3/src/api/infra/demo01contact/index.ts',
        ], array_values(array_filter(array_keys($files), static fn(string $path): bool => str_starts_with($path, 'yudao-ui-'))));
        $routes = $files[$dir . 'Demo01ContactRoutes.php'];
        foreach (['page' => 'get', 'create' => 'post', 'update' => 'put', 'delete' => 'delete', 'delete-list' => 'delete', 'get' => 'get'] as $action => $method) {
            self::assertStringContainsString('$routes->' . $method . "('/infra/demo01-contact/demo-course/" . $action . "', ", $routes, $action);
        }
        self::assertStringNotContainsString('list-by-', $routes);
        $errors = $files[$dir . 'Demo01ContactErrorCode.php'];
        self::assertStringContainsString('public static function demoCourseNotExists(): Code', $errors);
        self::assertStringNotContainsString('demoCourseExists', $errors);
        self::assertStringContainsString('public static function infraDemoGradeNotExists(): Code', $errors);
        self::assertStringContainsString('public static function infraDemoGradeExists(): Code', $errors);
        self::assertStringNotContainsString("'demoCourses' => 'raw'", $files[$dir . 'Demo01ContactSaveReqVO.php']);
        self::assertStringContainsString('public function selectPageByJoin(', $files[$dir . 'DemoCourseRepository.php']);
    }

    public function testInnerVueFiles(): void
    {
        [$fixtures] = self::load();
        $vue = 'yudao-ui-admin-vue3/src/views/infra/demo01contact/';
        self::assertSame([
            $vue . 'index.vue', $vue . 'Demo01ContactForm.vue',
            $vue . 'components/DemoCourseForm.vue', $vue . 'components/InfraDemoGradeForm.vue',
            $vue . 'components/DemoCourseList.vue', $vue . 'components/InfraDemoGradeList.vue',
            'yudao-ui-admin-vue3/src/api/infra/demo01contact/index.ts',
        ], array_values(array_filter(array_keys(self::files($fixtures, 'master-inner')), static fn(string $path): bool => str_starts_with($path, 'yudao-ui-'))));
    }
}
