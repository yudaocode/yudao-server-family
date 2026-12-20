<?php

declare(strict_types=1);

namespace app\framework\web;

use app\framework\web\binding\MultipartForm;
use app\framework\web\binding\Params;
use app\framework\web\json\JsonBody;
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
    private ?MultipartForm $multipartForm = null;
    private bool $multipartParsed = false;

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
     * Servlet 参数：查询串在前，请求体参数在后。application/x-www-form-urlencoded 表单体：
     * - POST 由 Tomcat 读，上限 2 MiB（maxPostSize），超限时没有表单参数；
     * - PUT、PATCH、DELETE 由 Spring Boot 默认启用的 FormContentFilter 读（FormHttpMessageConverter 读整个请求体，没有
     *   maxPostSize），参数同样排在查询串之后；
     * - 其它方法不读。
     * multipart/form-data 对任何方法都解析，文本字段是参数，解析失败时没有请求体参数（见 MultipartForm）。
     */
    public function parameters(): Params
    {
        if ($this->parameters !== null) {
            return $this->parameters;
        }
        $params = $this->queryParams();
        $multipart = $this->multipartForm();
        if ($multipart !== null) {
            return $this->parameters = $params->merge($multipart->params());
        }
        $contentType = strtolower(trim(explode(';', $this->headerValue('content-type'), 2)[0]));
        if ($contentType === 'application/x-www-form-urlencoded') {
            $method = $this->method();
            if ($method === 'POST') {
                $body = $this->rawBody();
                if (strlen($body) <= Params::MAX_FORM_BYTES) {
                    $params = $params->merge(Params::parse($body));
                }
            } elseif (in_array($method, ['PUT', 'PATCH', 'DELETE'], true)) {
                $params = $params->merge(Params::parse($this->rawBody()));
            }
        }

        return $this->parameters = $params;
    }

    /**
     * 本次请求的 multipart/form-data 内容（只解析一次）；Content-Type 不以 `multipart/form-data` 开头时为 null。
     *
     * 读取 multipart 正文要求 php.ini 或 FPM 池配置里 `enable_post_data_reading = Off`（php/docker/php.ini），否则 PHP
     * 在入口前自行解析 multipart、php://input 为空；没有关闭，或 PHP 已经解析过（`.user.ini` 在 SAPI 读取请求体之后才
     * 生效，ini_get 显示已关闭而 $_POST、$_FILES 已有内容）时按系统异常拒绝，不把空正文当作合法请求。
     */
    public function multipartForm(): ?MultipartForm
    {
        if ($this->multipartParsed) {
            return $this->multipartForm;
        }
        $this->multipartParsed = true;
        $contentType = $this->headerValue('content-type');
        if (!MultipartForm::isMultipart($contentType)) {
            return null;
        }
        if (filter_var(ini_get('enable_post_data_reading'), FILTER_VALIDATE_BOOL) || $_POST !== [] || $_FILES !== []) {
            throw new \RuntimeException('enable_post_data_reading 没有关闭，无法读取 multipart 请求体');
        }
        $length = (string) $this->server('CONTENT_LENGTH');
        $declared = preg_match('/^[0-9]{1,18}$/', $length) === 1 ? (int) $length : null;

        return $this->multipartForm = MultipartForm::parse($contentType, $declared, $this->rawBody(...));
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
