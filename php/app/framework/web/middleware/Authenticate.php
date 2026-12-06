<?php

declare(strict_types=1);

namespace app\framework\web\middleware;

use app\framework\web\HttpRequest;
use app\framework\web\WebSecurity;
use think\Response;

/**
 * 全局中间件：租户请求头与访问令牌（Java TenantContextWebFilter + TokenAuthenticationFilter）。
 */
final class Authenticate
{
    public function __construct(private readonly WebSecurity $security) {}

    public function handle(HttpRequest $request, \Closure $next): Response
    {
        return $this->security->authenticate($request) ?? $next($request);
    }
}
