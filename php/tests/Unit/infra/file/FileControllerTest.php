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

    private const string DIRECTORY_FILE = "Failed to convert property value of type 'org.springframework.web.multipart.support.StandardMultipartHttpServletRequest\$StandardMultipartFile' to required type 'java.lang.String' for property 'directory'; "
        . "Cannot convert value of type 'org.springframework.web.multipart.support.StandardMultipartHttpServletRequest\$StandardMultipartFile' to required type 'java.lang.String' for property 'directory': no matching editors or conversion strategy found";

    private const string DIRECTORY_FILES = "Failed to convert property value of type 'java.util.ArrayList' to required type 'java.lang.String' for property 'directory'; "
        . 'Failed to convert from type [java.util.ArrayList<?>] to type [@io.swagger.v3.oas.annotations.media.Schema java.lang.String] for value [[...]]';

    public function testUploadRejections(): void
    {
        $text = "--b\r\nContent-Disposition: form-data; name=\"file\"\r\n\r\nx\r\n";
        $file = "--b\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.txt\"\r\n\r\nx\r\n";
        $directory = "--b\r\nContent-Disposition: form-data; name=\"directory\"\r\n\r\n../a\r\n";
        $directoryFile = "--b\r\nContent-Disposition: form-data; name=\"directory\"; filename=\"d.txt\"\r\n\r\nx\r\n";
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
            // directory 传成文件，Java（Spring 6.2.19）实跑
            'directory 是文件' => ['', $file . $directoryFile, self::DIRECTORY_FILE],
            'directory 是多个文件' => ['', $file . $directoryFile . $directoryFile, self::DIRECTORY_FILES],
            'directory 文件先于必填' => ['', $directoryFile, self::DIRECTORY_FILE],
            'directory 文件覆盖文本' => ['', $file . $directoryFile . $directory, self::DIRECTORY_FILE],
            '没有 directory 文本时 file 的错误在前' => ['', $directoryFile . $text, self::MISMATCH],
            '有 directory 文本时按参数名排序' => ['', $text . $directory . $directoryFile, self::DIRECTORY_FILE],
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
