<?php

declare(strict_types=1);

namespace tests\Unit\infra\file;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\MultipartForm;
use app\framework\web\binding\Params;
use app\framework\web\HttpRequest;
use app\infra\file\FileController;
use PHPUnit\Framework\TestCase;

/**
 * 上传接口的参数绑定与校验，在写入文件之前失败，用不到存储。成功上传由 E2E 覆盖。
 */
final class FileControllerTest extends TestCase
{
    private const string MISMATCH = "Failed to convert property value of type 'java.lang.String' to required type 'org.springframework.web.multipart.MultipartFile' for property 'file'; "
        . "Cannot convert value of type 'java.lang.String' to required type 'org.springframework.web.multipart.MultipartFile' for property 'file': no matching editors or conversion strategy found";

    public function testUploadRejections(): void
    {
        $text = "--b\r\nContent-Disposition: form-data; name=\"file\"\r\n\r\nx\r\n";
        $file = "--b\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.txt\"\r\n\r\nx\r\n";
        $directory = "--b\r\nContent-Disposition: form-data; name=\"directory\"\r\n\r\n../a\r\n";
        $cases = [
            'file 是文本部件' => ['', $text, self::MISMATCH],
            '类型错误先于目录校验' => ['', $text . $directory, self::MISMATCH],
            'file 在查询串' => ['file=x', '', self::MISMATCH],
            '不是 multipart，file 在查询串' => ['file=x', null, self::MISMATCH],
            '没有 file' => ['', '', '文件附件不能为空'],
            '不是 multipart' => ['', null, '文件附件不能为空'],
            // 同时有文本与文件部件时取文件，走到目录校验
            '文本在前' => ['', $text . $file . $directory, '文件目录不正确'],
            '文件在前' => ['', $file . $text . $directory, '文件目录不正确'],
        ];
        foreach ($cases as $name => [$query, $parts, $message]) {
            try {
                self::controller()->uploadFile(self::request($query, $parts));
                self::fail($name);
            } catch (ServiceException $e) {
                self::assertSame([400, '请求参数不正确:' . $message], [$e->errorCode, $e->errorMsg], $name);
            }
        }
    }

    private static function controller(): FileController
    {
        $class = new \ReflectionClass(FileController::class);
        $controller = $class->newInstanceWithoutConstructor();
        $class->getProperty('config')->setValue($controller, YudaoConfig::fromEnv([
            'YUDAO_DATABASE_URL' => 'mysql://test:test@localhost/test',
            'YUDAO_REDIS_URL' => 'redis://localhost/0',
        ]));

        return $controller;
    }

    /**
     * @param ?string $parts multipart 的全部部件（不含结束行），null 表示不是 multipart 请求
     */
    private static function request(string $query, ?string $parts): HttpRequest
    {
        $form = $parts === null ? null : MultipartForm::parse('multipart/form-data; boundary=b', null, static fn(): string => $parts . "--b--\r\n");
        self::assertNull($form?->failure());

        return new class ($query, $form) extends HttpRequest {
            public function __construct(private readonly string $query, private readonly ?MultipartForm $form)
            {
                parent::__construct();
            }

            public function queryParams(): Params
            {
                return Params::parse($this->query);
            }

            public function multipartForm(): ?MultipartForm
            {
                return $this->form;
            }
        };
    }
}
