<?php

declare(strict_types=1);

namespace tests\Unit\framework\web\binding;

use app\framework\common\exception\ServiceException;
use app\framework\web\binding\MultipartForm;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/**
 * multipart/form-data 解析，用例同 Go `web/multipart_test.go` 的解析层部分（守卫顺序与响应由 E2E 覆盖）。
 */
final class MultipartFormTest extends TestCase
{
    private const string TYPE = 'multipart/form-data; boundary=b';

    private static function parse(string $body, ?int $declared = null, string $contentType = self::TYPE): MultipartForm
    {
        return MultipartForm::parse($contentType, $declared ?? strlen($body), static fn(): string => $body);
    }

    private static function part(string $headers, string $content): string
    {
        return "--b\r\n" . $headers . "\r\n\r\n" . $content . "\r\n";
    }

    /**
     * 只有合法的顶层表单部件（form-data 开头且带 name）是参数或文件：没有 Content-Disposition、attachment、没有 name、
     * 嵌套 multipart/mixed 的部件跳过且不计部件数；不规范的头不会让请求失败。
     */
    public function testSkipsNonFormDataParts(): void
    {
        $body = self::part('Content-Type: text/plain', 'no-disposition')
            . self::part('Content-Disposition: attachment; name="skip"', 'attachment')
            . self::part('Content-Disposition: form-data; filename="nofield.txt"', 'no-name')
            . self::part(
                "Content-Disposition: form-data; name=\"nested\"\r\nContent-Type: multipart/mixed; boundary=c",
                "--c\r\nContent-Disposition: file; filename=\"n.txt\"\r\n\r\nnested\r\n--c--",
            )
            . self::part('Content-Disposition: form-data; name=token', 'v')
            . self::part('Content-Disposition: form-data; name="q', 'w')
            . self::part('Content-Disposition: form-data; name="a"; filename=""', 'file')
            . str_repeat(self::part('Content-Disposition: form-data; name=f', 'x'), MultipartForm::MAX_PARTS - 3);
        $form = self::parse($body . "--b--\r\n");
        self::assertNull($form->error);
        self::assertSame(['token', '"q', 'f'], array_keys($form->values));
        self::assertSame(['v'], $form->values['token']);
        self::assertSame(['w'], $form->values['"q']);
        self::assertCount(MultipartForm::MAX_PARTS - 3, $form->values['f']);
        $file = $form->file('a');
        self::assertNotNull($file);
        self::assertSame('', $file->filename);
        self::assertSame('file', $file->content);
        self::assertSame(4, $file->size);

        // 再多一个合法部件就超过上限
        $over = self::parse($body . self::part('Content-Disposition: form-data; name=f', 'x') . "--b--\r\n");
        self::assertSame(MultipartForm::ERROR_LIMIT, $over->error);
        self::assertSame([], $over->params()->toArray());
        self::assertNull($over->file('a'));
    }

    /**
     * Tomcat 接受的部件再按 Spring ContentDisposition#parse 解析：裸参数让整个请求失败；Tomcat 跳过的部件不检查；
     * 超限先于它报。
     */
    public function testSpringDisposition(): void
    {
        $bare = "--b\r\nContent-Disposition: form-data; name=\"a\"; filename\r\n\r\nfile\r\n";
        $skipped = "--b\r\nContent-Disposition: attachment; name=\"a\"; foo\r\n\r\nx\r\n";
        $field = "--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n";
        self::assertSame(MultipartForm::ERROR_DISPOSITION, self::parse($bare . $field . "--b--\r\n")->error);
        $form = self::parse($skipped . $field . "--b--\r\n");
        self::assertNull($form->error);
        self::assertSame(['f' => ['x']], $form->values);
        self::assertSame(MultipartForm::ERROR_LIMIT, self::parse($bare . str_repeat($field, MultipartForm::MAX_PARTS) . "--b--\r\n")->error);
    }

    /**
     * @return list<array{string, bool, ?string}>
     */
    public static function contentTypes(): array
    {
        return [
            ['Multipart/Form-Data; boundary=b', true, null],
            ['multipart/form-data', true, MultipartForm::ERROR_BOUNDARY],
            ['multipart/form-data; boundary=', true, MultipartForm::ERROR_BOUNDARY],
            ['multipart/form-data; boundary=b; boundary=c', true, MultipartForm::ERROR_BOUNDARY],
            ['multipart/form-data;; boundary', true, MultipartForm::ERROR_BOUNDARY],
            ['multipart/form-data; boundary="b"', true, null],
            ['multipart/form-data; charset=utf-8; boundary=b;', true, null],
            ['multipart/mixed; boundary=b', false, null],
            ['text/plain; boundary=b', false, null],
        ];
    }

    /**
     * 按 `multipart/form-data` 前缀（不区分大小写）认定；参数不合法或缺 boundary 时失败，不当普通请求；其它 multipart
     * 类型不解析。
     */
    #[DataProvider('contentTypes')]
    public function testContentType(string $contentType, bool $multipart, ?string $error): void
    {
        self::assertSame($multipart, MultipartForm::isMultipart($contentType));
        if (!$multipart) {
            return;
        }
        $form = self::parse("--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n--b--\r\n", null, $contentType);
        self::assertSame($error, $form->error);
        if ($error === null) {
            self::assertSame(['f' => ['x']], $form->values);
        }
    }

    /**
     * Tomcat FileItemIteratorImpl#init 按声明的长度预先拒绝超过整包上限的请求（不读正文），刚好等于上限照常解析。
     */
    public function testDeclaredLength(): void
    {
        $body = "--b\r\nContent-Disposition: form-data; name=\"token\"\r\n\r\nv\r\n--b--\r\n";
        $read = false;
        $form = MultipartForm::parse(self::TYPE, MultipartForm::MAX_REQUEST_BYTES + 1, static function () use (&$read, $body): string {
            $read = true;

            return $body;
        });
        self::assertSame(MultipartForm::ERROR_LIMIT, $form->error);
        self::assertFalse($read);
        self::assertSame(['token' => ['v']], self::parse($body, MultipartForm::MAX_REQUEST_BYTES)->values);
    }

    /**
     * 格式错误（畸形部件头、没有结尾分隔符）按系统异常，异常消息只有固定分类，不带请求头或正文原文；超限是 400。
     */
    public function testFailureHidesRequestData(): void
    {
        $secret = 'SECRET-TOKEN-VALUE';
        $bodies = [
            "--b\r\nContent-Disposition: form-data; name=f\r\n" . $secret . "\r\n\r\nx\r\n--b--\r\n",
            "--b\r\nContent-Disposition: form-data; name=f\r\n\r\n" . $secret,
            "--b\r\nContent-Disposition: form-data; name=\"" . $secret . '"; ' . $secret . "\r\n\r\nx\r\n--b--\r\n",
        ];
        foreach ($bodies as $body) {
            $failure = self::parse($body)->failure();
            self::assertInstanceOf(\RuntimeException::class, $failure);
            self::assertNotInstanceOf(ServiceException::class, $failure);
            self::assertStringNotContainsString($secret, $failure->getMessage());
            self::assertStringContainsString('multipart', $failure->getMessage());
        }
        $limit = self::parse("--b\r\nContent-Disposition: form-data; name=f\r\n\r\n" . str_repeat('x', MultipartForm::MAX_POST_SIZE + 1) . "\r\n--b--\r\n");
        $failure = $limit->failure();
        self::assertInstanceOf(ServiceException::class, $failure);
        self::assertSame(400, $failure->errorCode);
        self::assertSame('上传文件过大，请调整后重试', $failure->errorMsg);
        self::assertNull(self::parse("--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n--b--\r\n")->failure());
    }

    /**
     * 单个部件上限 16 MiB（文件部件按此判断；文本字段另受合计 2 MiB 约束），部件头上限 512 字节。
     */
    public function testItemAndHeaderLimits(): void
    {
        $file = static fn(int $size): string => "--b\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.bin\"\r\n\r\n"
            . str_repeat('x', $size) . "\r\n--b--\r\n";
        $ok = self::parse($file(MultipartForm::MAX_ITEM_BYTES));
        self::assertNull($ok->error);
        self::assertSame(MultipartForm::MAX_ITEM_BYTES, $ok->file('file')?->size);
        self::assertSame(MultipartForm::ERROR_LIMIT, self::parse($file(MultipartForm::MAX_ITEM_BYTES + 1))->error);

        $longHeader = "--b\r\nContent-Disposition: form-data; name=f\r\nX-Pad: " . str_repeat('p', MultipartForm::MAX_HEADER_BYTES) . "\r\n\r\nx\r\n--b--\r\n";
        self::assertSame(MultipartForm::ERROR_LIMIT, self::parse($longHeader)->error);
    }

    /**
     * 部件头按原始字节计，含结尾的空行（Tomcat 10.1.55 MultipartStream#readHeaders）：512 通过，513、514 超限，
     * 超限先于部件头的格式错误。冒号后有无空格、没有 name 的部件在 512、513 上的取值同 Rust `limits_match_tomcat` 的 Java
     * 实跑结果，其余来自 Tomcat 源码。
     */
    public function testHeaderSizeCountsRawBytes(): void
    {
        $disposition = 'Content-Disposition: form-data; name="file"; filename="a.txt"';
        $variants = [
            '冒号后有空格' => $disposition . "\r\nX-Pad: ",
            '冒号后没有空格' => $disposition . "\r\nX-Pad:",
            '多余的空白' => $disposition . "\r\nX-Pad:   \t ",
            '折行' => $disposition . "\r\nX-Fold: a\r\n   b\r\nX-Pad: ",
            '没有 name 的部件' => "Content-Disposition: form-data\r\nX-Pad: ",
        ];
        foreach ($variants as $name => $start) {
            foreach ([512 => null, 513 => MultipartForm::ERROR_LIMIT, 514 => MultipartForm::ERROR_LIMIT] as $total => $error) {
                $headers = $start . str_repeat('p', $total - strlen($start) - 4);
                self::assertSame($total, strlen($headers . "\r\n\r\n"));
                self::assertSame($error, self::parse(self::part($headers, 'abc') . "--b--\r\n")->error, $name . ' ' . $total);
            }
        }

        // 第二个部件同样检查
        $second = self::part($disposition, 'abc') . self::part($disposition . "\r\nX-Pad: " . str_repeat('p', 513), 'abc') . "--b--\r\n";
        self::assertSame(MultipartForm::ERROR_LIMIT, self::parse($second)->error);
        // 没有冒号的行：没有超限时是格式错误，超限时先报超限
        self::assertSame(MultipartForm::ERROR_MALFORMED, self::parse(self::part("broken\r\n" . $disposition, 'abc') . "--b--\r\n")->error);
        self::assertSame(MultipartForm::ERROR_LIMIT, self::parse(self::part("broken\r\nX-Pad: " . str_repeat('p', 513), 'abc') . "--b--\r\n")->error);
        // 正文在部件头结束之前结束：剩余 512 字节是格式错误，513 字节是超限
        self::assertSame(MultipartForm::ERROR_MALFORMED, self::parse("--b\r\nX-Pad: " . str_repeat('p', 505))->error);
        self::assertSame(MultipartForm::ERROR_LIMIT, self::parse("--b\r\nX-Pad: " . str_repeat('p', 506))->error);
        // 没有部件头的部件跳过，其后的内容不计入部件头
        self::assertNull(self::parse("--b\r\n\r\n" . str_repeat('x', 600) . "\r\n--b--\r\n")->error);
    }
}
