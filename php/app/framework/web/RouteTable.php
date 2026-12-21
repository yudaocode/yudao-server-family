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
    /** @var list<array{method: 'GET'|'POST'|'PUT'|'DELETE', path: string, access: Access, handler: array{class-string, string}}> */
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
     * @param 'GET'|'POST'|'PUT'|'DELETE' $method
     * @param array{class-string, string} $handler
     */
    private function add(string $method, string $path, array $handler, Access $access): void
    {
        $this->routes[] = ['method' => $method, 'path' => $this->prefix . $path, 'access' => $access, 'handler' => $handler];
    }

    /**
     * 并入另一张表（另一个前缀，如 `/app-api`）的路由：未匹配路由的处理只有一个，404、405 与忽略租户要按全部路由判断。
     */
    public function addAll(self $other): void
    {
        array_push($this->routes, ...$other->routes);
    }

    /**
     * @return list<array{method: 'GET'|'POST'|'PUT'|'DELETE', path: string, access: Access, handler: array{class-string, string}}>
     */
    public function routes(): array
    {
        return $this->routes;
    }

    public function register(Route $route): void
    {
        foreach ($this->routes as $item) {
            foreach (self::thinkRules($item['path']) as [$rule, $patterns]) {
                $route->rule($rule, $item['handler'], $item['method'])
                    ->middleware(Guard::class, $item['access'])
                    ->pattern($patterns)
                    ->completeMatch(true);
                if ($item['method'] === 'GET') {
                    $route->rule($rule, $item['handler'], 'HEAD')
                        ->middleware(Guard::class, $item['access']->forHead())
                        ->pattern($patterns)
                        ->completeMatch(true);
                }
            }
        }
        $table = $this;
        $route->miss(static function (HttpRequest $request, WebSecurity $security) use ($table): \think\Response {
            $path = $request->requestPath();
            $ignore = $table->isTenantIgnorePath($path);
            if ($table->hasPath($path)) {
                return $security->noMethod($request, $ignore, $table->isPathPermitAll($path));
            }

            return $security->noRoute($request, $ignore);
        });
    }

    public function hasPath(string $path): bool
    {
        foreach ($this->routes as $item) {
            if (self::matches($item['path'], $path)) {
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
            if ($item['access']->tenantIgnore && self::matches($item['path'], $path)) {
                return true;
            }
        }

        return false;
    }

    /**
     * 是否由模块按路径放行（不限方法，Access::pathPermitAllTenantIgnore）：方法不匹配时匿名请求也不要求登录，直接 405。
     */
    public function isPathPermitAll(string $path): bool
    {
        foreach ($this->routes as $item) {
            if ($item['access']->pathPermitAll && self::matches($item['path'], $path)) {
                return true;
            }
        }

        return false;
    }

    /**
     * 路由路径是否匹配请求路径。字面路径整段相等；带变量的路径（只用于文件下载 `/{configId}/get/**`）里 `{名}` 匹配一个
     * 非空的路径段，结尾的 `/**` 照 AntPathMatcher 与 PathPattern 匹配零个或多个路径段：`/get`、`/get/` 与 `/get/…`
     * 都匹配（Java 9be291b8 实跑：`/get` 进入控制器后因路径为空按系统异常，共用 E2E test_download_without_path）。
     */
    public static function matches(string $pattern, string $path): bool
    {
        if (!str_contains($pattern, '{') && !str_contains($pattern, '*')) {
            return $pattern === $path;
        }

        return preg_match(self::patternRegex($pattern), $path) === 1;
    }

    private static function patternRegex(string $pattern): string
    {
        $wildcard = str_ends_with($pattern, '/**');
        $fixed = $wildcard ? substr($pattern, 0, -3) : $pattern;
        $parts = preg_split('/(\{\w+\})/', $fixed, -1, PREG_SPLIT_DELIM_CAPTURE) ?: [];
        $regex = implode('', array_map(
            static fn(string $part): string => str_starts_with($part, '{') ? '[^\/]+' : preg_quote($part, '#'),
            $parts,
        ));

        return '#\A' . $regex . ($wildcard ? '(?:\/.*)?' : '') . '\z#s';
    }

    /**
     * 登记到 ThinkPHP 的规则：结尾是 `/**` 时另登记去掉它的规则（零个路径段）。
     *
     * @return list<array{0: string, 1: array<string, string>}>
     */
    private static function thinkRules(string $path): array
    {
        $rules = [self::thinkRule($path)];
        if (str_ends_with($path, '/**')) {
            $rules[] = self::thinkRule(substr($path, 0, -3));
        }

        return $rules;
    }

    /**
     * 登记到 ThinkPHP 的规则与变量的正则：`{名}` 写成 `<名>`（一个非空路径段），结尾的 `/**` 写成 `/<wildcard>`（任意
     * 剩余部分，可以为空）。
     *
     * @return array{0: string, 1: array<string, string>}
     */
    private static function thinkRule(string $path): array
    {
        $patterns = [];
        $rule = preg_replace_callback('/\{(\w+)\}/', static function (array $m) use (&$patterns): string {
            $patterns[$m[1]] = '[^\/]+';

            return '<' . $m[1] . '>';
        }, ltrim($path, '/')) ?? '';
        if (str_ends_with($rule, '/**')) {
            $rule = substr($rule, 0, -3) . '/<wildcard>';
            $patterns['wildcard'] = '[\s\S]*';
        }

        return [$rule, $patterns];
    }
}
