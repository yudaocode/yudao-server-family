<?php

declare(strict_types=1);

namespace tests\Unit\framework\web;

use app\framework\config\YudaoConfig;
use app\framework\web\OpenApiDocument;
use app\framework\web\RouteTable;
use PHPUnit\Framework\TestCase;

final class OpenApiDocumentTest extends TestCase
{
    public function testOptIn(): void
    {
        $env = ['YUDAO_DATABASE_URL' => 'mysql://user@localhost/test', 'YUDAO_REDIS_URL' => 'redis://localhost/0'];
        self::assertFalse(YudaoConfig::fromEnv($env)->openapiEnable);
        self::assertTrue(YudaoConfig::fromEnv($env + ['YUDAO_OPENAPI_ENABLE' => 'true'])->openapiEnable);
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
        $doc = json_decode(OpenApiDocument::create($admin, true)->toJson(), true, flags: JSON_THROW_ON_ERROR);
        $paths = $doc['paths'];
        foreach ($admin->routes() as $route) {
            $key = str_replace('**', '{path}', $route['path']);
            $operation = $paths[$key][strtolower($route['method'])];
            self::assertNotEmpty($operation['responses'], $key);
            self::assertSame($route['access']->permitAll ? [] : [['bearerAuth' => []], ['queryToken' => []]], $operation['security'], $key);
        }
        self::assertCount(277, $paths);
        $schemas = $doc['components']['schemas'];
        foreach ($paths as $path => $item) {
            foreach ($item as $operation) {
                $schema = $operation['requestBody']['content']['application/json']['schema'] ?? null;
                if ($schema !== null) {
                    $schema = isset($schema['$ref']) ? $schemas[substr($schema['$ref'], strlen('#/components/schemas/'))] : $schema;
                    self::assertNotEmpty($schema['properties'] ?? [], $path);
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
