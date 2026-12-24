<?php

declare(strict_types=1);

namespace tests\Unit\system\user;

use app\framework\common\exception\ServiceException;
use app\framework\web\binding\MultipartForm;
use app\framework\web\HttpRequest;
use app\system\user\UserImportController;
use PHPUnit\Framework\TestCase;

/**
 * 用户导入缺少文件部件：取文件在判定权限、读取 Excel 之前，用不到依赖。登录与租户校验在进入 Controller 之前，由 E2E 覆盖。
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
            $form = $body === null ? null : MultipartForm::parse('multipart/form-data; boundary=b', null, static fn(): string => $body);
            self::assertNull($form?->failure(), $name);
            $request = new class ($form) extends HttpRequest {
                public function __construct(private readonly ?MultipartForm $form)
                {
                    parent::__construct();
                }

                public function multipartForm(): ?MultipartForm
                {
                    return $this->form;
                }
            };
            try {
                $controller->importExcel($request);
                self::fail($name);
            } catch (\RuntimeException $e) {
                self::assertNotInstanceOf(ServiceException::class, $e, $name);
                self::assertSame('缺少文件部件 file', $e->getMessage(), $name);
            }
        }
    }
}
