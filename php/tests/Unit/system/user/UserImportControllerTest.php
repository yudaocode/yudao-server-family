<?php

declare(strict_types=1);

namespace tests\Unit\system\user;

use app\framework\common\exception\ServiceException;
use app\framework\web\binding\MultipartForm;
use app\framework\web\HttpRequest;
use app\system\user\UserImportController;
use PHPUnit\Framework\TestCase;

/**
 * 用户导入缺少文件部件、updateSupport 传成文件：绑定参数在判定权限、读取 Excel 之前，用不到依赖。登录与租户校验在进入 Controller 之前，由 E2E 覆盖。
 */
final class UserImportControllerTest extends TestCase
{
    public function testMissingFileIsSystemError(): void
    {
        $controller = (new \ReflectionClass(UserImportController::class))->newInstanceWithoutConstructor();
        $bodies = [
            '只有文本部件' => "--b\r\nContent-Disposition: form-data; name=\"other\"\r\n\r\nx\r\n--b--\r\n",
            'file 没有文件名' => "--b\r\nContent-Disposition: form-data; name=\"file\"\r\n\r\nx\r\n--b--\r\n",
            '文件部件叫别的名字' => "--b\r\nContent-Disposition: form-data; name=\"files\"; filename=\"a.xlsx\"\r\n\r\nx\r\n--b--\r\n",
            '不是 multipart' => null,
        ];
        foreach ($bodies as $name => $body) {
            try {
                $controller->importExcel(self::request($body));
                self::fail($name);
            } catch (\RuntimeException $e) {
                self::assertNotInstanceOf(ServiceException::class, $e, $name);
                self::assertSame('缺少文件部件 file', $e->getMessage(), $name);
            }
        }
    }

    /**
     * 期望来自 Java（Spring 6.2.19）实跑：同名文件部件优先于文本。
     */
    public function testUpdateSupportFileIsTypeMismatch(): void
    {
        $controller = (new \ReflectionClass(UserImportController::class))->newInstanceWithoutConstructor();
        $file = "--b\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.xlsx\"\r\n\r\nx\r\n";
        $text = "--b\r\nContent-Disposition: form-data; name=\"updateSupport\"\r\n\r\ntrue\r\n";
        $support = "--b\r\nContent-Disposition: form-data; name=\"updateSupport\"; filename=\"b.txt\"\r\n\r\ntrue\r\n";
        $type = 'org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile';
        $one = "'{$type}' to required type 'java.lang.Boolean'; Cannot convert value of type '{$type}' to required type 'java.lang.Boolean' for property 'updateSupport': "
            . "PropertyEditor [org.springframework.beans.propertyeditors.CustomBooleanEditor] returned inappropriate value of type '{$type}'";
        $many = "'java.util.ArrayList' to required type 'java.lang.Boolean'; Failed to convert from type [java.util.ArrayList<?>] to type "
            . '[@org.springframework.web.bind.annotation.RequestParam java.lang.Boolean] for value [[...]]';
        foreach ([[$file . $support, $one], [$file . $text . $support, $one], [$file . $support . $support, $many]] as $index => [$parts, $message]) {
            try {
                $controller->importExcel(self::request($parts . "--b--\r\n"));
                self::fail((string) $index);
            } catch (ServiceException $e) {
                self::assertSame(400, $e->errorCode, (string) $index);
                self::assertStringEndsWith("Method parameter 'updateSupport': Failed to convert value of type " . $message, $e->errorMsg, (string) $index);
            }
        }
    }

    private static function request(?string $body): HttpRequest
    {
        $form = $body === null ? null : MultipartForm::parse('multipart/form-data; boundary=b', null, static fn(): string => $body);
        self::assertNull($form?->failure());

        return new class ($form) extends HttpRequest {
            public function __construct(private readonly ?MultipartForm $form)
            {
                parent::__construct();
            }

            public function multipartForm(): ?MultipartForm
            {
                return $this->form;
            }
        };
    }
}
