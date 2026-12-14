<?php

declare(strict_types=1);

namespace tests\Unit\system\mail;

use app\system\mail\jsoup\Jsoup;
use PHPUnit\Framework\TestCase;

/**
 * 邮件正文的 Jsoup 处理与 Jsoup 1.24.1 实跑输出逐字节比对（同 Go mail/jsoup_test.go 与同一份语料）。
 *
 * 语料 tests/fixtures/system/mail/jsoup_cases.tsv.gz 复制自 go/internal/system/mail/testdata：手选 2743 条（含全部 2125 个
 * HTML5 实体名、超深嵌套与超长文本）、种子 20260722 的随机 4000 条与变异 2000 条；每行为 base64(输入) TAB base64(输出)，
 * 整体 gzip。生成方式见 Go 测试文件的注释。
 */
final class JsoupTest extends TestCase
{
    /** 语料用例总数，文件被截断时测试失败 */
    private const CASE_COUNT = 8743;

    public function testFormatHtmlMatchesJsoup(): void
    {
        self::assertSame(self::CASE_COUNT, $this->runCases(__DIR__ . '/../../../fixtures/system/mail/jsoup_cases.tsv.gz'));
    }

    /** 用环境变量 JSOUP_EXTRA_CASES 指向的额外语料（格式同上，可为未压缩 .tsv）做临时差分，未设置时跳过。 */
    public function testFormatHtmlExtraCorpus(): void
    {
        $path = getenv('JSOUP_EXTRA_CASES');
        if (!\is_string($path) || $path === '') {
            self::markTestSkipped('未设置 JSOUP_EXTRA_CASES');
        }
        self::assertGreaterThan(0, $this->runCases($path));
    }

    public function testSimpleCases(): void
    {
        self::assertSame('', Jsoup::formatHtml(''));
        self::assertSame('<div class="a">x</div>', Jsoup::formatHtml('<div class=a>x</div>'));
        self::assertSame('<div><code>a &amp;&lt; b</code></div>', Jsoup::formatHtml('<pre id="p"><code class="c">a &amp;< b</code></pre>'));
    }

    private function runCases(string $path): int
    {
        $raw = file_get_contents($path);
        self::assertIsString($raw, '读不到语料 ' . $path);
        if (str_ends_with($path, '.gz')) {
            $raw = gzdecode($raw);
            self::assertIsString($raw, '语料解压失败');
        }
        $total = 0;
        $bad = [];
        foreach (explode("\n", rtrim($raw, "\n")) as $line) {
            $parts = explode("\t", $line);
            self::assertCount(2, $parts, '第 ' . ($total + 1) . ' 行格式错误');
            $in = base64_decode($parts[0], true);
            $want = base64_decode($parts[1], true);
            self::assertIsString($in, '第 ' . ($total + 1) . ' 行 base64 错误');
            self::assertIsString($want, '第 ' . ($total + 1) . ' 行 base64 错误');
            $total++;
            $got = Jsoup::formatHtml($in);
            if ($got !== $want && \count($bad) < 5) {
                $bad[] = \sprintf("用例 %d 不一致\n输入: %s\n期望: %s\n实际: %s", $total, self::abbr($in), self::abbr($want), self::abbr($got));
            } elseif ($got !== $want) {
                $bad[] = (string) $total;
            }
        }
        self::assertSame([], $bad, \count($bad) . " 个用例不一致\n" . implode("\n", \array_slice($bad, 0, 5)));
        return $total;
    }

    private static function abbr(string $s): string
    {
        $s = addcslashes($s, "\0..\37");
        return \strlen($s) > 300 ? substr($s, 0, 300) . '…(' . \strlen($s) . ' 字节)' : $s;
    }
}
