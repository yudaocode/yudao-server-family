<?php

declare(strict_types=1);

namespace app\framework\web;

use think\Request;

/**
 * ThinkPHP 请求对象的收窄版本：
 * - 请求方法只取 REQUEST_METHOD，不接受 `_method` 表单字段与 X-HTTP-Method-Override（Spring Boot 默认不启用
 *   HiddenHttpMethodFilter，也不认这个头）；
 * - 参数表按原始 QUERY_STRING 与表单体自己解析（见 Params）；
 * - 携带本请求的 RequestContext。
 */
class HttpRequest extends Request
{
    private ?RequestContext $requestContext = null;
    private ?Params $queryParams = null;
    private ?Params $parameters = null;
    private ?string $rawBody = null;

    public function method(bool $origin = false): string
    {
        return strtoupper((string) ($this->server('REQUEST_METHOD') ?: 'GET'));
    }

    public function context(): RequestContext
    {
        return $this->requestContext ??= new RequestContext();
    }

    /**
     * 请求路径（不含查询串），保留大小写与结尾斜杠：取代理传入的 PATH_INFO（Nginx 解码、规范化后的 $uri），
     * 没有时取 REQUEST_URI 的路径部分。
     */
    public function requestPath(): string
    {
        $pathInfo = (string) $this->server('PATH_INFO');
        if ($pathInfo !== '') {
            return $pathInfo;
        }
        $uri = (string) $this->server('REQUEST_URI');
        $index = strpos($uri, '?');

        return rawurldecode($index === false ? $uri : substr($uri, 0, $index));
    }

    /**
     * 路由匹配用的路径只来自 requestPath，不接受 `?s=` 查询参数改写（ThinkPHP 默认的 var_pathinfo）。只去掉开头的
     * 一个斜杠：`//admin-api/...` 不会匹配到路由，与安全守卫按 requestPath 判断的前缀保持一致。
     */
    public function pathinfo(): string
    {
        $path = $this->requestPath();

        return str_starts_with($path, '/') ? substr($path, 1) : $path;
    }

    public function queryParams(): Params
    {
        return $this->queryParams ??= Params::parse((string) $this->server('QUERY_STRING'));
    }

    /**
     * Servlet 参数：查询串在前，POST 的 application/x-www-form-urlencoded 表单体在后（只在 POST 时读，上限 2 MiB，
     * 超限时没有表单参数）。
     */
    public function parameters(): Params
    {
        if ($this->parameters !== null) {
            return $this->parameters;
        }
        $params = $this->queryParams();
        $contentType = strtolower(trim(explode(';', $this->headerValue('content-type'), 2)[0]));
        if ($this->method() === 'POST' && $contentType === 'application/x-www-form-urlencoded') {
            $body = $this->rawBody();
            if (strlen($body) <= Params::MAX_FORM_BYTES) {
                $params = $params->merge(Params::parse($body));
            }
        }

        return $this->parameters = $params;
    }

    /**
     * 原始请求体（只读一次并缓存）。
     */
    public function rawBody(): string
    {
        if ($this->rawBody === null) {
            $body = file_get_contents('php://input', false, null, 0, JsonBody::MAX_BYTES + 1);
            $this->rawBody = $body === false ? '' : $body;
        }

        return $this->rawBody;
    }

    /**
     * `@RequestBody` 的 JSON 对象。
     */
    public function jsonBody(): \stdClass
    {
        return JsonBody::decode($this->headerValue('content-type'), $this->rawBody());
    }

    public function headerValue(string $name): string
    {
        $value = $this->header($name, '');

        return is_string($value) ? $value : '';
    }
}
