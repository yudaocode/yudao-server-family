<?php

declare(strict_types=1);

namespace tests\Unit\infra\file;

use app\framework\common\exception\ServiceException;
use app\infra\enums\ErrorCode;
use app\infra\file\FileService;
use app\infra\file\filetype\FileTypes;
use app\infra\file\FileTypeUtils;
use PHPUnit\Framework\TestCase;
use tests\Unit\infra\file\filetype\Fixtures;

/**
 * 上传的类型校验与下载响应头的 Java 实跑对照（同 Go `TestUploadAndAttachmentMatchJava`）：期望来自 UploadProbe.java
 * （tika-core 3.3.1、hutool 5.8.48、JDK 17.0.17）对 filetype/corpus.zip 的 377 份语料各配 59 个文件名的实跑
 * （tests/fixtures/infra/file/upload_probe.tsv.gz，复制自 go/internal/infra/file/testdata）：
 * - upload：按头部内容与文件名识别的类型、FileServiceImpl#validateContentType 是否放行、appendExtension 后的文件名；
 * - attach：FileTypeUtils#writeAttachment 选定的 Content-Type、inline/attachment 与是否加 CSP sandbox。
 */
final class FileUploadProbeTest extends TestCase
{
    private const string PROBE = __DIR__ . '/../../../fixtures/infra/file/upload_probe.tsv.gz';

    public function testUploadAndAttachmentMatchJava(): void
    {
        $raw = file_get_contents(self::PROBE);
        self::assertIsString($raw);
        $text = gzdecode($raw);
        self::assertIsString($text);
        $corpus = Fixtures::corpus();
        $validate = new \ReflectionMethod(FileService::class, 'validateContentType');
        $append = new \ReflectionMethod(FileService::class, 'appendExtension');
        $cases = 0;
        foreach (Fixtures::tsvRows($text) as $fields) {
            self::assertCount(4, $fields);
            [$id, $name, $upload, $attach] = $fields;
            $key = str_ends_with($id, '.bin') ? substr($id, 0, -4) : $id;
            self::assertArrayHasKey($key, $corpus, '语料 ' . $id . ' 不在 corpus.zip 里');
            $data = $corpus[$key];

            $type = FileTypes::detect(substr($data, 0, FileTypes::DETECT_LIMIT), $name);
            try {
                $validate->invoke(null, $type, $name);
                $got = $type . ' OK ' . $append->invoke(null, $name, $type);
            } catch (ServiceException $e) {
                self::assertSame(ErrorCode::fileTypeNotAllowed()->code, $e->errorCode);
                $got = $type . ' NOT_ALLOWED';
            }
            self::assertSame($upload, $got, 'upload ' . $id . ' ' . $name);

            $response = FileTypeUtils::attachment($name, $data);
            self::assertSame($data, $response->getContent());
            self::assertSame('nosniff', $response->getHeader('X-Content-Type-Options'));
            $disposition = explode(';', (string) $response->getHeader('Content-Disposition'), 2)[0];
            // 探针记的是传给 setContentType 的类型，Tomcat 再补字符集
            $contentType = (string) $response->getHeader('Content-Type');
            self::assertStringEndsWith(';charset=UTF-8', $contentType);
            $result = substr($contentType, 0, -strlen(';charset=UTF-8')) . ' ' . $disposition;
            if ($response->getHeader('Content-Security-Policy') === 'sandbox') {
                $result .= ' sandbox';
            }
            self::assertSame($attach, $result, 'attach ' . $id . ' ' . $name);
            $cases++;
        }
        // 377 份语料各配 59 个文件名：读取中断或文件被截短时测试失败，而不是少比对几条
        self::assertSame(377 * 59, $cases);
    }

    /**
     * 期望来自 Tomcat 10.1.55 实跑：setCharacterEncoding("UTF-8") 之后 setContentType。
     */
    public function testAttachmentKeepsOwnCharset(): void
    {
        $response = FileTypeUtils::attachment('a', 'BA' . str_repeat("\0", 12) . 'BM');
        self::assertSame('image/x-os2-graphics;charset=binary', $response->getHeader('Content-Type'));
    }
}
