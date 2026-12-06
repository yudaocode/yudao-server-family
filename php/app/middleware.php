<?php

declare(strict_types=1);

// 全局中间件，按顺序执行：CORS（Spring Security 之外的 CorsFilter）→ API 访问日志（ApiAccessLogFilter，在认证之外）→
// 租户请求头与访问令牌。
return [
    app\framework\web\middleware\Cors::class,
    app\framework\web\middleware\ApiAccessLog::class,
    app\framework\web\middleware\Authenticate::class,
];
