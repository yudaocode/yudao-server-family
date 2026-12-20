<?php

declare(strict_types=1);

// 全局中间件，按顺序执行：请求地址防火墙（Tomcat 连接器与 StrictHttpFirewall 的拒绝）→ CORS（Spring Security 之外的
// CorsFilter）→ API 访问日志（ApiAccessLogFilter，在认证之外）→ 租户请求头与访问令牌。
return [
    app\framework\web\middleware\HttpFirewall::class,
    app\framework\web\middleware\Cors::class,
    app\framework\web\middleware\ApiAccessLog::class,
    app\framework\web\middleware\Authenticate::class,
];
