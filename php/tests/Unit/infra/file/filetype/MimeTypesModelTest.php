<?php

declare(strict_types=1);

namespace tests\Unit\infra\file\filetype;

use app\infra\file\filetype\JavaStrings;
use app\infra\file\filetype\MimeTypes;
use PHPUnit\Framework\TestCase;

/**
 * 把解析 tika-mimetypes.xml 后的内部模型与 Java 探针 DumpModel 的转储比对：转储全文约 300KB，不入库，
 * 仓库里只保存 SHA-256（model.sha256）。设置环境变量 TIKA_MODEL_DUMP 指定输出路径可得到 PHP 侧全文，
 * 与 Java 探针的 results/model-java.tsv 用 diff 对照。
 */
final class MimeTypesModelTest extends TestCase
{
    /**
     * 对应探针 DumpModel.esc：反斜杠与非可打印 ASCII 转成 \uXXXX。
     */
    private static function escapeDump(string $s): string
    {
        $b = '';
        foreach (JavaStrings::utf16Units($s) as $u) {
            if ($u === 0x5C) {
                $b .= '\\\\';
            } elseif ($u < 0x20 || $u > 0x7E) {
                $b .= sprintf('\u%04x', $u);
            } else {
                $b .= chr($u);
            }
        }

        return $b;
    }

    /**
     * @param array<array-key, mixed> $map
     * @return list<string>
     */
    private static function sortedKeys(array $map): array
    {
        $keys = array_map('strval', array_keys($map));
        usort($keys, static fn(string $a, string $b): int => JavaStrings::compare($a, $b));

        return $keys;
    }

    /**
     * 生成与 Java 探针 DumpModel 同格式的内部模型转储，用于逐行比对 magic 排序、root-XML、文件名模式和类型表。
     */
    private static function buildModelDump(MimeTypes $m): string
    {
        $sb = '';
        foreach ($m->magics() as $i => $mg) {
            $sb .= sprintf("M\t%d\t%d\t%d\t%s\t%s\n", $i, $mg->priority, $mg->size(), $mg->typ->name(), self::escapeDump($mg->str));
        }
        foreach ($m->xmls() as $i => $x) {
            foreach ($x->rootXml as [$ns, $local]) {
                $sb .= sprintf(
                    "X\t%d\t%s\t%s\t%s\n",
                    $i,
                    $x->name(),
                    self::escapeDump($ns === '' ? 'null' : $ns),
                    self::escapeDump($local === '' ? 'null' : $local),
                );
            }
        }
        $names = $m->patterns()->names();
        foreach (self::sortedKeys($names) as $k) {
            $sb .= sprintf("N\t%s\t%s\n", self::escapeDump($k), $names[$k]->name());
        }
        $extensions = $m->patterns()->extensions();
        foreach (self::sortedKeys($extensions) as $k) {
            $sb .= sprintf("E\t%s\t%s\n", self::escapeDump($k), $extensions[$k]->name());
        }
        foreach ($m->patterns()->sortedGlobs() as $g) {
            $sb .= sprintf("G\t%s\t%s\n", self::escapeDump($g->key), $g->typ->name());
        }
        $sb .= sprintf("L\t%d\t%d\n", $m->patterns()->minExtLen(), $m->patterns()->maxExtLen());
        $types = $m->types();
        foreach (self::sortedKeys($types) as $k) {
            $mt = $types[$k];
            $sup = $m->registry()->getSupertype($mt->typ);
            $aliases = [];
            foreach ($m->registry()->entries() as $a => $canonical) {
                if ($canonical->equals($mt->typ) && (string) $a !== $mt->typ->toString()) {
                    $aliases[] = (string) $a;
                }
            }
            usort($aliases, static fn(string $a, string $b): int => JavaStrings::compare($a, $b));
            $sb .= sprintf(
                "T\t%s\t%s\t%s\t%s\t%s\t%s\n",
                $k,
                $mt->name(),
                $mt->interpreted ? 'true' : 'false',
                implode(',', $mt->extensions),
                $sup === null ? 'null' : $sup->toString(),
                implode(',', $aliases),
            );
        }

        return $sb;
    }

    public function testModelDumpMatchesJava(): void
    {
        $dump = self::buildModelDump(MimeTypes::getDefault());
        $path = getenv('TIKA_MODEL_DUMP');
        if (is_string($path) && $path !== '') {
            file_put_contents($path, $dump);
        }
        $want = trim(Fixtures::read('model.sha256'));
        self::assertSame($want, hash('sha256', $dump), '内部模型转储与 Java 不一致（设置 TIKA_MODEL_DUMP 导出后与 results/model-java.tsv 对比）');
    }

    public function testResourcesAreEmbedded(): void
    {
        $dir = dirname(__DIR__, 5) . '/app/infra/file/filetype/resources';
        self::assertFileExists($dir . '/tika-mimetypes.xml');
        self::assertFileExists($dir . '/NOTICE');
    }

    public function testModelLoadsOncePerProcess(): void
    {
        self::assertSame(MimeTypes::getDefault(), MimeTypes::getDefault());
    }
}
