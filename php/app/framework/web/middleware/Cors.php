<?php

declare(strict_types=1);

namespace app\framework\web\middleware;

use app\framework\web\HttpRequest;
use think\Response;

/**
 * Java YudaoWebAutoConfiguration#corsFilterBean（Spring CorsFilter + DefaultCorsProcessor）：允许任意来源模式、
 * 任意请求头与方法，携带凭据，不设置 Max-Age。预检请求直接返回 200 空响应体；多个值用 "," 连接。
 */
final class Cors
{
    public function handle(HttpRequest $request, \Closure $next): Response
    {
        $origin = $request->headerValue('origin');
        if ($origin === '' || $this->isSameOrigin($request, $origin)) {
            return $next($request);
        }
        $requestMethod = $request->headerValue('access-control-request-method');
        $preflight = $request->method() === 'OPTIONS' && $requestMethod !== '';
        $headers = [
            'Vary' => 'Origin,Access-Control-Request-Method,Access-Control-Request-Headers',
            'Access-Control-Allow-Origin' => $origin,
        ];
        if ($preflight) {
            $headers['Access-Control-Allow-Methods'] = $requestMethod;
            $requested = array_values(array_filter(
                array_map('trim', explode(',', $request->headerValue('access-control-request-headers'))),
                static fn(string $item): bool => $item !== '',
            ));
            if ($requested !== []) {
                $headers['Access-Control-Allow-Headers'] = implode(',', $requested);
            }
        }
        $headers['Access-Control-Allow-Credentials'] = 'true';
        if ($preflight) {
            return Response::create('', 'html', 200)->header($headers + ['Content-Type' => '']);
        }

        return $next($request)->header($headers);
    }

    /**
     * Spring CorsUtils#isCorsRequest：Origin 与请求的协议、主机、端口一致时不是跨域请求。
     */
    private function isSameOrigin(HttpRequest $request, string $origin): bool
    {
        $scheme = $request->isSsl() ? 'https' : 'http';

        return strcasecmp($origin, $scheme . '://' . $request->headerValue('host')) === 0;
    }
}
