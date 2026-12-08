<?php

declare(strict_types=1);

namespace tests\Unit\infra\codegen;

use app\infra\codegen\CodegenColumnDO;
use app\infra\codegen\CodegenTableDO;
use app\infra\codegen\engine\CodegenEngine;
use app\infra\codegen\engine\UnsupportedTemplateException;
use PHPUnit\Framework\TestCase;

/**
 * 生成结果对照 Java 实跑：sql/sql.sql 与 Vue3 Element Plus 的三个文件逐字节一致（SHA-256），Java 报错的夹具同样报错。
 * 夹具与基准取自 Go（`go/internal/infra/codegen/testdata`，来源见 golden.json 的 source），复制到 tests/fixtures。
 */
final class CodegenEngineTest extends TestCase
{
    private const string FIXTURES = __DIR__ . '/../../../fixtures/infra/codegen/';

    /**
     * @return array{0: list<array<string, mixed>>, 1: array<string, array<string, mixed>>}
     */
    private static function load(): array
    {
        $fixtures = json_decode((string) file_get_contents(self::FIXTURES . 'fixtures.json'), true, 512, JSON_THROW_ON_ERROR);
        $golden = json_decode((string) file_get_contents(self::FIXTURES . 'golden.json'), true, 512, JSON_THROW_ON_ERROR);
        self::assertIsArray($fixtures);
        self::assertIsArray($golden);
        $byName = [];
        foreach ($golden['cases'] as $case) {
            $byName[$case['case']] = $case;
        }
        self::assertCount(count($byName), $fixtures['cases']);
        self::assertGreaterThanOrEqual(50, count($byName));

        return [$fixtures['cases'], $byName];
    }

    /**
     * @param array<string, mixed> $case
     * @return array{0: string, 1: CodegenTableDO, 2: list<CodegenColumnDO>}
     */
    private static function inputs(array $case): array
    {
        self::assertIsArray($case['table']);
        self::assertIsArray($case['columns']);
        $columns = array_values(array_map(static fn(array $column): CodegenColumnDO => CodegenColumnDO::fromArray($column), $case['columns']));

        return [is_string($case['dbType'] ?? null) ? $case['dbType'] : 'MYSQL', CodegenTableDO::fromArray($case['table']), $columns];
    }

    public function testExecuteMatchesJava(): void
    {
        [$fixtures, $golden] = self::load();
        $compared = 0;
        foreach ($fixtures as $case) {
            $name = (string) $case['name'];
            $want = $golden[$name];
            [$dbType, $table, $columns] = self::inputs($case);
            if (($want['error'] ?? false) === true) {
                try {
                    CodegenEngine::execute($dbType, $table, $columns);
                    self::fail($name . '：Java 报错，PHP 没有报错');
                } catch (\RuntimeException $e) {
                    self::assertStringContainsString('Java 属性名为空', $e->getMessage(), $name);
                }
                continue;
            }
            $got = [];
            foreach (CodegenEngine::execute($dbType, $table, $columns) as [$path, $code]) {
                if ($path === 'sql/sql.sql' || str_starts_with($path, 'yudao-ui-')) {
                    $got[] = [$path, hash('sha256', $code)];
                }
            }
            self::assertSame($want['files'], $got, $name);
            $compared += count($got);
        }
        self::assertGreaterThanOrEqual(200, $compared);
    }

    public function testPhpFiles(): void
    {
        [$fixtures, $golden] = self::load();
        $count = 0;
        foreach ($fixtures as $case) {
            if (($golden[(string) $case['name']]['error'] ?? false) === true) {
                continue;
            }
            [$dbType, $table, $columns] = self::inputs($case);
            $files = CodegenEngine::execute($dbType, $table, $columns);
            $php = array_values(array_filter($files, static fn(array $file): bool => str_ends_with($file[0], '.php')));
            self::assertCount(8, $php);
            foreach ($php as [$path, $code]) {
                self::assertStringStartsWith('php/app/' . $table->moduleName . '/' . $table->businessName . '/', $path);
                self::assertStringStartsWith("<?php\n\ndeclare(strict_types=1);\n\nnamespace app\\" . $table->moduleName . '\\' . $table->businessName . ";\n", $code);
                self::assertStringNotContainsString("\n\n\n", $code, $path);
                self::assertDoesNotMatchRegularExpression('/[ \t]$/m', $code, $path);
                $count++;
            }
        }
        self::assertGreaterThanOrEqual(8 * 50, $count);
    }

    public function testPhpOutline(): void
    {
        [$fixtures] = self::load();
        [$dbType, $table, $columns] = self::inputs($fixtures[0]);
        $files = [];
        foreach (CodegenEngine::execute($dbType, $table, $columns) as [$path, $code]) {
            $files[$path] = $code;
        }
        $dir = 'php/app/infra/demo01contact/';
        self::assertSame([
            $dir . 'Demo01ContactDO.php', $dir . 'Demo01ContactSaveReqVO.php', $dir . 'Demo01ContactPageReqVO.php',
            $dir . 'Demo01ContactRepository.php', $dir . 'Demo01ContactService.php', $dir . 'Demo01ContactController.php',
            $dir . 'Demo01ContactRoutes.php', $dir . 'Demo01ContactErrorCode.php', 'sql/sql.sql',
            'yudao-ui-admin-vue3/src/views/infra/demo01contact/index.vue',
            'yudao-ui-admin-vue3/src/views/infra/demo01contact/Demo01ContactForm.vue',
            'yudao-ui-admin-vue3/src/api/infra/demo01contact/index.ts',
        ], array_keys($files));
        self::assertStringContainsString("public const string TABLE = 'yudao_demo01_contact';", $files[$dir . 'Demo01ContactDO.php']);
        self::assertStringContainsString(
            "\$routes->post('/infra/demo01-contact/create', [Demo01ContactController::class, 'createDemo01Contact'], Access::permission('infra:demo01-contact:create'));",
            $files[$dir . 'Demo01ContactRoutes.php'],
        );
    }

    public function testUnsupportedTemplates(): void
    {
        [$fixtures] = self::load();
        [$dbType, $table, $columns] = self::inputs($fixtures[0]);
        foreach ([[10, 1], [30, 1], [40, 1], [20, 2], [20, 10], [20, 11], [20, 12]] as [$frontType, $templateType]) {
            $data = $fixtures[0]['table'];
            self::assertIsArray($data);
            $data['frontType'] = $frontType;
            $data['templateType'] = $templateType;
            try {
                CodegenEngine::execute($dbType, CodegenTableDO::fromArray($data), $columns);
                self::fail($frontType . '/' . $templateType);
            } catch (UnsupportedTemplateException) {
                $this->addToAssertionCount(1);
            }
        }
    }

    public function testPrettyCode(): void
    {
        self::assertSame("a\n}\nb\n  }", CodegenEngine::prettyCode("a,\n}\nb,\n  }", 'codegen/vue3/views/index.vue.vm'));
        self::assertSame("x\ny", CodegenEngine::prettyCode("x\nimport { dateFormatter }\ny\n", 'codegen/vue3/x.vm'));
    }
}
