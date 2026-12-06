<?php

declare(strict_types=1);

namespace app\framework\web;

use app\framework\web\middleware\Guard;
use think\Route;

/**
 * 显式路由表：每条路由登记方法、路径、访问规则与处理方法，再注册进 ThinkPHP 路由。
 *
 * - GET 路由同时登记 HEAD（Spring RequestMethodsRequestCondition 让 GET 映射接受 HEAD），HEAD 不继承 @PermitAll；
 * - 未匹配的路由按本表区分 404 与 405，忽略租户的路径按本表判断（TenantSecurityWebFilter 的 ignoreUrls 不分方法）。
 */
final class RouteTable
{
    /** @var list<array{method: string, path: string, access: Access, handler: array{class-string, string}}> */
    private array $routes = [];

    public function __construct(private readonly string $prefix) {}

    /**
     * @param array{class-string, string} $handler
     */
    public function get(string $path, array $handler, Access $access): void
    {
        $this->add('GET', $path, $handler, $access);
    }

    /**
     * @param array{class-string, string} $handler
     */
    public function post(string $path, array $handler, Access $access): void
    {
        $this->add('POST', $path, $handler, $access);
    }

    /**
     * @param array{class-string, string} $handler
     */
    public function put(string $path, array $handler, Access $access): void
    {
        $this->add('PUT', $path, $handler, $access);
    }

    /**
     * @param array{class-string, string} $handler
     */
    public function delete(string $path, array $handler, Access $access): void
    {
        $this->add('DELETE', $path, $handler, $access);
    }

    /**
     * @param array{class-string, string} $handler
     */
    private function add(string $method, string $path, array $handler, Access $access): void
    {
        $this->routes[] = ['method' => $method, 'path' => $this->prefix . $path, 'access' => $access, 'handler' => $handler];
    }

    /**
     * @return list<array{method: string, path: string, access: Access, handler: array{class-string, string}}>
     */
    public function routes(): array
    {
        return $this->routes;
    }

    public function register(Route $route): void
    {
        foreach ($this->routes as $item) {
            $rule = ltrim($item['path'], '/');
            $route->rule($rule, $item['handler'], $item['method'])
                ->middleware(Guard::class, $item['access'])
                ->completeMatch(true);
            if ($item['method'] === 'GET') {
                $route->rule($rule, $item['handler'], 'HEAD')
                    ->middleware(Guard::class, $item['access']->forHead())
                    ->completeMatch(true);
            }
        }
        $table = $this;
        $route->miss(static function (HttpRequest $request, WebSecurity $security) use ($table): \think\Response {
            $path = $request->requestPath();
            $ignore = $table->isTenantIgnorePath($path);
            if ($table->hasPath($path)) {
                return $security->noMethod($request, $ignore);
            }

            return $security->noRoute($request, $ignore);
        });
    }

    public function hasPath(string $path): bool
    {
        foreach ($this->routes as $item) {
            if ($item['path'] === $path) {
                return true;
            }
        }

        return false;
    }

    /**
     * 是否是 @TenantIgnore 路由的路径（AntPathMatcher 的字面路径：是否以 `/` 结尾必须一致）。
     */
    public function isTenantIgnorePath(string $path): bool
    {
        foreach ($this->routes as $item) {
            if ($item['access']->tenantIgnore && $item['path'] === $path) {
                return true;
            }
        }

        return false;
    }
}
