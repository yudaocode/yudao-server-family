<?php

declare(strict_types=1);

namespace tests\Unit\framework\web;

use app\framework\config\YudaoConfig;
use app\framework\web\Access;
use app\framework\web\OpenApiDocument;
use app\framework\web\RequestVO;
use app\framework\web\ResponseVO;
use app\framework\web\RouteTable;
use app\system\post\PostDO;
use OpenApi\Attributes as OA;
use PHPUnit\Framework\TestCase;

final class OpenApiDocumentTest extends TestCase
{
    public function testOptIn(): void
    {
        $env = ['YUDAO_DATABASE_URL' => 'mysql://user@localhost/test', 'YUDAO_REDIS_URL' => 'redis://localhost/0'];
        self::assertFalse(YudaoConfig::fromEnv($env)->openapiEnable);
        self::assertTrue(YudaoConfig::fromEnv($env + ['YUDAO_OPENAPI_ENABLE' => 'true'])->openapiEnable);
    }

    public function testDuplicateComponentKeepsFirst(): void
    {
        $controller = new #[OA\Schema(schema: 'PostRespVO', type: 'object')] class {
            #[ResponseVO(PostDO::class)]
            public function get(): void {}
        };
        $routes = new RouteTable('/admin-api');
        $routes->get('/it/get', [$controller::class, 'get'], Access::authenticated());
        $doc = json_decode(OpenApiDocument::create($routes, false)->toJson(), true, flags: JSON_THROW_ON_ERROR);
        self::assertSame(['PostRespVO' => ['type' => 'object']], $doc['components']['schemas']);
    }

    public function testRegisteredMethodsAndAuthentication(): void
    {
        $admin = new RouteTable('/admin-api');
        $app = new RouteTable('/app-api');
        foreach (['system', 'infra'] as $module) {
            $register = require dirname(__DIR__, 4) . '/route/' . $module . '.php';
            $register($admin, $app);
        }
        $admin->addAll($app);
        // 组件重名时后登记的字段会丢，新增的 VO 要避开已有名字
        $sources = [];
        foreach ($admin->routes() as $route) {
            $handler = new \ReflectionMethod(...$route['handler']);
            foreach ($handler->getDeclaringClass()->getAttributes(OA\Schema::class) as $i => $attribute) {
                $sources[$attribute->newInstance()->schema][$handler->class . '#' . $i] = true;
            }
            foreach ($handler->getAttributes(RequestVO::class) as $attribute) {
                $vo = $attribute->newInstance();
                $sources[$vo->schemaName()][$vo->class] = true;
            }
            foreach ($handler->getAttributes(ResponseVO::class) as $attribute) {
                $vo = $attribute->newInstance();
                if ($vo->schemaName() !== null) {
                    $sources[$vo->schemaName()][$vo->type . '::' . $vo->method] = true;
                }
            }
        }
        self::assertNotEmpty($sources);
        self::assertSame([], array_filter($sources, static fn(array $list): bool => count($list) > 1), '接口文档组件重名');
        $doc = json_decode(OpenApiDocument::create($admin, true)->toJson(), true, flags: JSON_THROW_ON_ERROR);
        $paths = $doc['paths'];
        foreach ($admin->routes() as $route) {
            $key = str_replace('**', '{path}', $route['path']);
            $operation = $paths[$key][strtolower($route['method'])];
            self::assertNotEmpty($operation['responses'], $key);
            self::assertSame($route['access']->permitAll ? [] : [['bearerAuth' => []], ['queryToken' => []]], $operation['security'], $key);
        }
        self::assertCount(275, $paths);
        $schemas = $doc['components']['schemas'];
        foreach ($paths as $path => $item) {
            foreach ($item as $operation) {
                $schema = $operation['requestBody']['content']['application/json']['schema'] ?? null;
                if ($schema !== null) {
                    $schema = isset($schema['$ref']) ? $schemas[substr($schema['$ref'], strlen('#/components/schemas/'))] : $schema;
                    self::assertNotEmpty($schema['properties'] ?? [], $path);
                }
                // 握手与 SSE 不返回 CommonResult
                if (str_starts_with($path, '/infra/')) {
                    continue;
                }
                self::assertNotEmpty($operation['tags'] ?? [], $path);
                self::assertNotEmpty($operation['summary'] ?? '', $path);
                $content = $operation['responses']['200']['content'] ?? [];
                self::assertCount(1, $content, $path);
                $schema = $content['application/json']['schema'] ?? null;
                if ($schema !== null) {
                    $schema = isset($schema['$ref']) ? $schemas[substr($schema['$ref'], strlen('#/components/schemas/'))] : $schema;
                    self::assertTrue(isset($schema['properties']['data']) || isset($schema['properties']['repData']), $path);
                }
            }
        }
        self::assertSame(['name', 'handlerName', 'cronExpression', 'retryCount', 'retryInterval'], $schemas['JobSaveReqVO']['required']);
        self::assertSame(['type' => 'integer', 'format' => 'int64'], $schemas['JobSaveReqVO']['properties']['id']);
        self::assertSame(['username'], $schemas['UserSaveReqVO']['required']);
        self::assertSame(['type' => 'array', 'items' => ['type' => 'integer', 'format' => 'int64']], $schemas['UserSaveReqVO']['properties']['postIds']);
        self::assertContains('redirectUris', $schemas['OAuth2ClientSaveReqVO']['required']);
        self::assertSame(['table', 'columns'], $schemas['CodegenUpdateReqVO']['required']);
        self::assertSame(['type' => 'string'], $schemas['CodegenUpdateReqVO']['properties']['table']['properties']['tableName']);
        self::assertSame(['type' => 'boolean'], $schemas['CodegenUpdateReqVO']['properties']['columns']['items']['properties']['primaryKey']);
        self::assertSame('integer', $schemas['TenantSaveReqVO']['properties']['expireTime']['type']);
        $data = static fn(string $path): array => $paths[$path]['get']['responses']['200']['content']['application/json']['schema']['properties']['data'];
        self::assertSame([['$ref' => '#/components/schemas/PostRespVO'], ['type' => 'null']], $data('/admin-api/system/post/get')['anyOf']);
        self::assertSame(['id', 'name', 'code', 'sort', 'status', 'remark', 'createTime'], array_keys($schemas['PostRespVO']['properties']));
        self::assertSame(['id', 'name'], $schemas['PostSimpleRespVO']['required']);
        self::assertSame(['type' => 'array', 'items' => ['$ref' => '#/components/schemas/PostRespVO']], $data('/admin-api/system/post/page')['properties']['list']);
        self::assertSame(['array', 'null'], $data('/admin-api/system/post/simple-list')['type']);
        self::assertSame(['object', 'null'], $schemas['AuthLoginResult']['properties']['data']['type']);
        self::assertStringNotContainsString('"nullable":true', json_encode($doc, JSON_THROW_ON_ERROR));
        self::assertSame('integer', $data('/admin-api/infra/job/get_next_times')['items']['type']);
        self::assertSame('object', $data('/admin-api/infra/codegen/detail')['properties']['columns']['items']['type']);
        self::assertSame(['object', 'null'], $schemas['FileConfigRespVO']['properties']['config']['type']);
        self::assertSame('binary', $paths['/admin-api/system/post/export-excel']['get']['responses']['200']['content']['application/vnd.ms-excel']['schema']['format']);
        $login = $paths['/admin-api/system/auth/login']['post'];
        self::assertSame('header', $login['parameters'][0]['in']);
        self::assertSame('#/components/schemas/AuthLoginReqVO', $login['requestBody']['content']['application/json']['schema']['$ref']);
        self::assertSame(['username', 'password'], $doc['components']['schemas']['AuthLoginReqVO']['required']);
        self::assertSame('query', $paths['/admin-api/system/auth/refresh-token']['post']['parameters'][0]['in']);
        self::assertSame('path', $paths['/admin-api/infra/file/{configId}/get/{path}']['get']['parameters'][0]['in']);
        self::assertArrayHasKey('multipart/form-data', $paths['/admin-api/infra/file/upload']['post']['requestBody']['content']);
        self::assertArrayHasKey('get', $paths['/infra/sse/connect']);
        self::assertArrayHasKey('post', $paths['/infra/sse/close']);
        self::assertArrayHasKey('get', $paths['/infra/ws']);
        self::assertArrayNotHasKey('/infra/sse/connect', json_decode(OpenApiDocument::create($admin, false)->toJson(), true, flags: JSON_THROW_ON_ERROR)['paths']);
    }
}
