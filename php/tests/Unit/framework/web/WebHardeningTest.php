<?php

declare(strict_types=1);

namespace tests\Unit\framework\web;

use app\framework\common\enums\UserType;
use app\framework\common\exception\ServiceException;
use app\framework\datapermission\DeptDataPermission;
use app\framework\security\LoginUser;
use app\framework\security\SecurityBackend;
use app\framework\web\Access;
use app\framework\web\HttpRequest;
use app\framework\web\json\JsonBigInteger;
use app\framework\web\json\JsonBody;
use app\framework\web\middleware\Guard;
use app\framework\web\Responses;
use app\framework\web\RouteTable;
use app\framework\web\WebSecurity;
use PHPUnit\Framework\TestCase;
use Psr\Log\NullLogger;

/**
 * 首轮评审的回归：租户头的数字解析、多斜杠路径、超出 64 位的 JSON 整数、权限码未判定时失败关闭。
 */
final class WebHardeningTest extends TestCase
{
    /** 9be291b 的 AppTenantController 和 AppDictDataController 只有前者带 @TenantIgnore。 */
    public function testAppLookupAccess(): void
    {
        $register = require __DIR__ . '/../../../../route/system.php';
        $app = new RouteTable('/app-api');
        $register(new RouteTable('/admin-api'), $app);
        $routes = array_column($app->routes(), 'access', 'path');
        self::assertEquals(Access::permitAllTenantIgnore(), $routes['/app-api/system/tenant/get-by-website']);
        self::assertEquals(Access::permitAll(), $routes['/app-api/system/dict-data/type']);
    }

    public function testTenantHeaderParsesLikeJava(): void
    {
        $cases = [
            '1' => 1, '01' => 1, '+7' => 7, '-0' => 0, '000' => 0, '-12' => -12,
            '9223372036854775807' => PHP_INT_MAX, '-9223372036854775808' => PHP_INT_MIN, '0009223372036854775807' => PHP_INT_MAX,
            '9223372036854775808' => null, '1.5' => null, '0x1' => null, '1e3' => null, ' 1' => null, '1\n' => null, '' => null, '+' => null,
        ];
        foreach ($cases as $value => $expected) {
            self::assertSame($expected, WebSecurity::parseLong((string) $value), var_export($value, true));
        }
        self::assertNull(WebSecurity::parseLong("1\n"));
    }

    public function testPathinfoStripsOneSlash(): void
    {
        $request = (new HttpRequest())->withServer(['PATH_INFO' => '//admin-api/system/auth/get-permission-info']);
        self::assertInstanceOf(HttpRequest::class, $request);
        self::assertSame('/admin-api/system/auth/get-permission-info', $request->pathinfo());

        $request = (new HttpRequest())->withServer(['PATH_INFO' => '/admin-api/system/auth/get-permission-info']);
        self::assertInstanceOf(HttpRequest::class, $request);
        self::assertSame('admin-api/system/auth/get-permission-info', $request->pathinfo());
    }

    public function testFormBodyParametersFollowServletAndFormContentFilter(): void
    {
        $request = static function (string $method, string $contentType, string $body): HttpRequest {
            $request = (new class extends HttpRequest {
                public string $body = '';

                public function rawBody(): string
                {
                    return $this->body;
                }
            })->withServer(['REQUEST_METHOD' => $method, 'QUERY_STRING' => 'id=9'])->withHeader(['content-type' => $contentType]);
            self::assertInstanceOf(HttpRequest::class, $request);
            self::assertObjectHasProperty('body', $request);
            $request->body = $body;

            return $request;
        };
        $form = 'application/x-www-form-urlencoded; charset=UTF-8';
        $big = 'processStatus=1&pad=' . str_repeat('a', 2 * 1024 * 1024);
        foreach (['PUT', 'PATCH', 'DELETE'] as $method) {
            $params = $request($method, $form, 'id=1&processStatus=2')->parameters();
            self::assertSame(['9', '1'], $params->all('id'), $method . '：查询串在前');
            self::assertSame('2', $params->first('processStatus'), $method);
            // FormContentFilter 读整个请求体，没有 Tomcat 的 maxPostSize
            self::assertSame('1', $request($method, $form, $big)->parameters()->first('processStatus'), $method);
        }
        self::assertSame('2', $request('POST', $form, 'processStatus=2')->parameters()->first('processStatus'));
        self::assertNull($request('POST', $form, $big)->parameters()->first('processStatus'), 'POST 超过 2 MiB 没有表单参数');
        self::assertNull($request('GET', $form, 'processStatus=2')->parameters()->first('processStatus'));
        self::assertNull($request('PUT', 'application/json', 'processStatus=2')->parameters()->first('processStatus'));
    }

    public function testOutOfRangeJsonIntegers(): void
    {
        $body = JsonBody::decode('application/json', '{"a":9223372036854775808,"b":-9223372036854775809,"c":9223372036854775807,'
            . '"d":[1,{"e":12345678901234567890}],"f":"9223372036854775808","g":9223372036854775807.0}');
        self::assertEquals(new JsonBigInteger('9223372036854775808'), $body->a);
        self::assertEquals(new JsonBigInteger('-9223372036854775809'), $body->b);
        self::assertSame(PHP_INT_MAX, $body->c);
        self::assertEquals(new JsonBigInteger('12345678901234567890'), $body->d[1]->e);
        self::assertSame('9223372036854775808', $body->f);

        self::assertSame('9223372036854775808', JsonBody::convert('a', 'string', $body->a));
        self::assertTrue(JsonBody::convert('a', 'bool', $body->a));
        // 浮点字面量 2^63 仍按 Jackson 取 long 最大值
        self::assertSame(PHP_INT_MAX, JsonBody::convert('g', 'long', $body->g));
        foreach (['long', 'int'] as $type) {
            try {
                JsonBody::convert('a', $type, $body->a);
                self::fail('超出 64 位的整数应当按系统异常');
            } catch (\RuntimeException $e) {
                self::assertSame('整数超出 a 的范围', $e->getMessage());
            }
        }
    }

    public function testDataPermissionFailsClosedWithoutTenant(): void
    {
        $request = new HttpRequest();
        $request->context()->loginUser = new LoginUser(1, UserType::ADMIN, 1, [], new \DateTimeImmutable('+1 hour'), []);
        $this->expectException(\RuntimeException::class);
        $this->expectExceptionMessage('没有租户上下文');
        WebSecurity::dataPermission($request);
    }

    public function testGuardFailsClosedWhenPermissionNotChecked(): void
    {
        $backend = new class implements SecurityBackend {
            public function checkAccessToken(string $token): LoginUser
            {
                throw new \LogicException('不会调用');
            }

            public function hasAnyPermissions(LoginUser $user, int $tenantId, array $permissions): bool
            {
                return true;
            }

            public function validTenant(int $tenantId): void {}

            public function getDeptDataPermission(LoginUser $user, int $tenantId): DeptDataPermission
            {
                return new DeptDataPermission(all: true);
            }
        };
        $guard = new Guard(new WebSecurity($backend, new NullLogger()), new NullLogger());
        $request = (new HttpRequest())->withServer(['PATH_INFO' => '/admin-api/infra/sse/send-demo', 'REQUEST_METHOD' => 'POST']);
        self::assertInstanceOf(HttpRequest::class, $request);
        $request->context()->loginUser = new LoginUser(1, UserType::ADMIN, 1, [], new \DateTimeImmutable('+1 hour'), []);

        $response = $guard->handle($request, static fn(): \think\Response => Responses::success('数据'), Access::permission('infra:sse:send'));
        self::assertSame('{"code":500,"data":null,"msg":"系统异常"}', $response->getContent());

        // 判定过权限码时照常返回
        $request = (new HttpRequest())->withServer(['PATH_INFO' => '/admin-api/infra/sse/send-demo', 'REQUEST_METHOD' => 'POST']);
        self::assertInstanceOf(HttpRequest::class, $request);
        $request->context()->loginUser = new LoginUser(1, UserType::ADMIN, 1, [], new \DateTimeImmutable('+1 hour'), []);
        $request->context()->backend = $backend;
        $response = $guard->handle($request, static function (HttpRequest $request): \think\Response {
            WebSecurity::authorize($request);

            return Responses::success('数据');
        }, Access::permission('infra:sse:send'));
        self::assertSame('{"code":0,"data":"数据","msg":""}', $response->getContent());

        // 取参校验先失败（还没判定权限码）：保留 400，不改成 500
        $request = (new HttpRequest())->withServer(['PATH_INFO' => '/admin-api/infra/sse/send-demo', 'REQUEST_METHOD' => 'POST']);
        self::assertInstanceOf(HttpRequest::class, $request);
        $request->context()->loginUser = new LoginUser(1, UserType::ADMIN, 1, [], new \DateTimeImmutable('+1 hour'), []);
        $response = $guard->handle($request, static fn(HttpRequest $request): \think\Response => Responses::fromThrowable(
            ServiceException::invalidParam('消息内容不能为空'),
            $request,
            new NullLogger(),
        ), Access::permission('infra:sse:send'));
        self::assertSame('{"code":400,"data":null,"msg":"请求参数不正确:消息内容不能为空"}', $response->getContent());
    }
}
