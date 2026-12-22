<?php

declare(strict_types=1);

namespace app\framework\web;

use app\framework\apilog\ApiRoutes;
use OpenApi\Attributes as OA;
use OpenApi\Context;
use OpenApi\Generator;

/** 路径、请求方法与安全规则来自实际路由，参数与正文由 Controller 的 swagger-php 属性描述。 */
final class OpenApiDocument
{
    private const string VERSION = '3.1.0';

    public static function create(RouteTable $table, bool $sseEnabled): OA\OpenApi
    {
        // 标注不经 swagger-php 扫描，版本要由上下文给出，否则可空字段按 3.0 的 nullable 输出
        Generator::$context = new Context(['version' => self::VERSION]);
        try {
            return self::build($table, $sseEnabled);
        } finally {
            Generator::$context = null;
        }
    }

    private static function build(RouteTable $table, bool $sseEnabled): OA\OpenApi
    {
        $security = [['bearerAuth' => []], ['queryToken' => []]];
        $paths = [];
        $schemas = [];
        foreach ($table->routes() as $route) {
            $method = $route['method'];
            $path = str_replace('**', '{path}', $route['path']);
            $access = $route['access'];
            $handler = new \ReflectionMethod(...$route['handler']);
            $controller = $handler->getDeclaringClass();
            $schemas[$controller->getName()] ??= array_map(
                static fn(\ReflectionAttribute $attr): OA\Schema => $attr->newInstance(),
                $controller->getAttributes(OA\Schema::class),
            );
            $parameters = [];
            foreach ($handler->getAttributes(OA\Parameter::class) as $attribute) {
                $parameters[] = $attribute->newInstance();
            }
            if (!$access->tenantIgnore) {
                $parameters[] = new OA\Parameter(name: 'tenant-id', in: 'header', required: $access->permitAll, schema: new OA\Schema(type: 'integer'));
            }
            $body = ($handler->getAttributes(OA\RequestBody::class)[0] ?? null)?->newInstance();
            $requestVO = ($handler->getAttributes(RequestVO::class)[0] ?? null)?->newInstance();
            if ($requestVO !== null) {
                $schemas[$requestVO->class] ??= [$requestVO->schema()];
                $body = new OA\RequestBody(required: true, content: new OA\MediaType(
                    mediaType: 'application/json',
                    schema: new OA\Schema(ref: '#/components/schemas/' . $requestVO->schemaName()),
                ));
            }
            $response = ($handler->getAttributes(OA\Response::class)[0] ?? null)?->newInstance();
            $responseVO = ($handler->getAttributes(ResponseVO::class)[0] ?? null)?->newInstance();
            if ($responseVO !== null) {
                $response = $responseVO->response();
                if ($responseVO->schemaName() !== null) {
                    $schemas[$responseVO->type . '::' . $responseVO->method] ??= [$responseVO->schema()];
                }
            }
            $metadata = ApiRoutes::ROUTES[$method . ' ' . $route['path']] ?? null;
            $arguments = [
                'summary' => $metadata[1] ?? $handler->getName(),
                'tags' => [$metadata[0] ?? 'API'],
                'security' => $access->permitAll ? [] : $security,
                'parameters' => $parameters,
                'requestBody' => $body,
                'responses' => [$response ?? new OA\Response(response: 200, description: '操作结果')],
                'x' => $access->permissions ? ['permissions' => $access->permissions] : null,
            ];
            $item = $paths[$path] ??= new OA\PathItem(path: $path);
            match ($method) {
                'GET' => $item->get = new OA\Get(...$arguments),
                'POST' => $item->post = new OA\Post(...$arguments),
                'PUT' => $item->put = new OA\Put(...$arguments),
                'DELETE' => $item->delete = new OA\Delete(...$arguments),
            };
            // RouteTable 还允许空的文件路径。OpenAPI 的路径参数必须必填，因此单列这两种请求。
            if (str_ends_with($route['path'], '/**')) {
                $base = substr($route['path'], 0, -3);
                foreach ([$base, $base . '/'] as $emptyPath) {
                    $paths[$emptyPath] = new OA\PathItem(path: $emptyPath, get: new OA\Get(
                        summary: '下载文件（未指定文件路径）',
                        security: $access->permitAll ? [] : $security,
                        parameters: array_values(array_filter($parameters, static fn(OA\Parameter $param): bool => $param->name !== 'path')),
                        responses: [new OA\Response(response: 200, description: '未指定路径，返回系统异常')],
                    ));
                }
            }
        }

        // Workerman 在独立网关登记握手和 SSE，不经过 ThinkPHP 的 RouteTable。
        $paths[] = new OA\PathItem(path: '/infra/ws', get: new OA\Get(
            summary: 'WebSocket 握手',
            security: $security,
            responses: [new OA\Response(response: 101, description: '切换协议')],
        ));
        if ($sseEnabled) {
            $paths[] = new OA\PathItem(path: '/infra/sse/connect', get: new OA\Get(
                summary: '建立 SSE 连接',
                security: $security,
                parameters: [new OA\Parameter(name: 'clientId', in: 'query', required: false, schema: new OA\Schema(type: 'string'))],
                responses: [new OA\Response(response: 200, description: '事件流')],
            ));
            $paths[] = new OA\PathItem(path: '/infra/sse/close', post: new OA\Post(
                summary: '关闭 SSE 连接',
                security: $security,
                parameters: [new OA\Parameter(name: 'connectionId', in: 'query', required: true, schema: new OA\Schema(type: 'string'))],
                responses: [new OA\Response(response: 200, description: '操作结果')],
            ));
        }

        // 组件名取短类名，不同模块可能重名；重名时后一个会覆盖前一个，字段就对不上接口了
        $components = [];
        foreach ($schemas as $source => $list) {
            foreach ($list as $schema) {
                if (isset($components[$schema->schema])) {
                    throw new \LogicException('OpenAPI 组件重名：' . $schema->schema . '（' . $source . '）');
                }
                $components[$schema->schema] = $schema;
            }
        }

        return new OA\OpenApi(
            openapi: self::VERSION,
            info: new OA\Info(version: '1.0', title: '芋道 System + Infra'),
            paths: array_values($paths),
            components: new OA\Components(
                schemas: array_values($components),
                securitySchemes: [
                    new OA\SecurityScheme(securityScheme: 'bearerAuth', type: 'http', scheme: 'bearer'),
                    new OA\SecurityScheme(securityScheme: 'queryToken', type: 'apiKey', name: 'token', in: 'query'),
                ],
            ),
        );
    }
}
