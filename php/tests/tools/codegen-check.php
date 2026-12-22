<?php

declare(strict_types=1);

// 代码生成的自测工具（composer codegen-check 的第一步）：把每组夹具生成的 PHP 后端代码写到 var/codegen-check/gen/cNN/，
// 命名空间改成 gen\cNN\... 以免重名；随后由 composer 脚本对这些文件跑 PHPStan（tests/tools/codegen-phpstan.neon）与
// php-cs-fixer。预期失败的夹具（生成时抛异常）只打印原因。

require __DIR__ . '/../../vendor/autoload.php';

use app\infra\codegen\CodegenColumnDO;
use app\infra\codegen\CodegenTableDO;
use app\infra\codegen\engine\CodegenEngine;
use tests\Unit\infra\codegen\CodegenEngineMasterTest;

$root = __DIR__ . '/../../var/codegen-check/gen';
if (is_dir($root)) {
    $items = new RecursiveIteratorIterator(
        new RecursiveDirectoryIterator($root, FilesystemIterator::SKIP_DOTS),
        RecursiveIteratorIterator::CHILD_FIRST,
    );
    foreach ($items as $item) {
        /** @var SplFileInfo $item */
        $item->isDir() ? rmdir($item->getPathname()) : unlink($item->getPathname());
    }
}

$fixtures = json_decode((string) file_get_contents(__DIR__ . '/../fixtures/infra/codegen/fixtures.json'), true, 512, JSON_THROW_ON_ERROR);
if (!is_array($fixtures) || !is_array($fixtures['cases'] ?? null)) {
    fwrite(STDERR, "fixtures.json 格式不对\n");
    exit(1);
}
$tree = json_decode((string) file_get_contents(__DIR__ . '/../fixtures/infra/codegen/tree.json'), true, 512, JSON_THROW_ON_ERROR);
$fixtures['cases'][] = $tree['fixture'];
$generators = [];
foreach ($fixtures['cases'] as $index => $case) {
    /** @var array{name: string, dbType?: string, table: array<string, mixed>, columns: list<array<string, mixed>>} $case */
    $table = CodegenTableDO::fromArray($case['table']);
    $columns = array_map(static fn(array $column): CodegenColumnDO => CodegenColumnDO::fromArray($column), $case['columns']);
    $generators[] = [sprintf('c%02d', (int) $index), $case['name'], static fn(): array => CodegenEngine::execute($case['dbType'] ?? 'MYSQL', $table, $columns)];
}
// 主子表
foreach (CodegenEngineMasterTest::load()[0] as $index => $case) {
    $generators[] = [sprintf('m%02d', $index), (string) $case['name'], static fn(): array => CodegenEngineMasterTest::execute($case)];
}
$count = 0;
foreach ($generators as [$prefix, $name, $generate]) {
    try {
        $files = $generate();
    } catch (RuntimeException $e) {
        echo $name, '：', $e->getMessage(), "\n";
        continue;
    }
    foreach ($files as [$path, $code]) {
        if (!str_ends_with($path, '.php')) {
            continue;
        }
        $target = $root . '/' . $prefix . '/' . basename($path);
        if (!is_dir(dirname($target)) && !mkdir(dirname($target), 0o777, true)) {
            fwrite(STDERR, '无法创建目录 ' . dirname($target) . "\n");
            exit(1);
        }
        file_put_contents($target, str_replace('namespace app\\', 'namespace gen\\' . $prefix . '\\', $code));
        $count++;
    }
}
echo "生成 PHP 文件 {$count} 个\n";
