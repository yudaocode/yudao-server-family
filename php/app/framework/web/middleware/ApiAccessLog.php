<?php

declare(strict_types=1);

namespace app\framework\web\middleware;

use app\framework\apilog\ApiAccessLogRecord;
use app\framework\apilog\ApiLogWriter;
use app\framework\apilog\RequestParamMap;
use app\framework\config\YudaoConfig;
use app\framework\web\ApiLogs;
use app\framework\web\ClientInfo;
use app\framework\web\HttpRequest;
use Psr\Log\LoggerInterface;
use think\App;
use think\Response;

/**
 * 全局中间件：API 访问日志（Java ApiAccessLogFilter，在 TenantContextWebFilter 里层、Spring Security 外层），并在请求
 * 结束时写入本请求的 API 错误日志（GlobalExceptionHandler#createExceptionLog 记下的那条）。
 *
 * - /admin-api、/app-api 下的请求，进入之前取参数表与 JSON 请求体（避免之后的处理改动）、记开始时间，返回时记结束
 *   时间；结果码只取经 Spring MVC 写出的统一响应（RequestContext::mvcResponse），过滤器直接写出的错误记 0 与空串；
 *   匹配到的处理器 @ApiAccessLog(enable = false) 时不记。
 * - 租户：切换租户时记用户自己的租户（TenantVisitContextInterceptor#afterCompletion 换回后写入），否则为请求的租户
 *   编号，没有时为 0，与路由是否忽略租户无关。
 * - 写入时机：Java 异步写入；这里在 ThinkPHP 的 HttpEnd 阶段（end）生成并写入，FPM 已用 fastcgi_finish_request 发出
 *   响应：请求参数的脱敏、写库都不占用请求耗时，大请求体耗尽内存时也只丢这条日志。写入失败只记日志（列超长时
 *   MySQL 拒绝、这条丢失，与 Java 一致）。
 *
 * ThinkPHP 的 Middleware::end 按类名从容器取出处理本请求的同一个实例，所以请求状态可以放在实例属性里（FPM 下容器按
 * 请求创建）。
 */
final class ApiAccessLog
{
    /** 统一响应超过这个长度时不整段解码，只从开头取 code、从结尾取 msg。 */
    private const int RESULT_DECODE_MAX_BYTES = 65536;

    private ?HttpRequest $request = null;

    /** @var array{0: string, 1: \DateTimeImmutable, 2: \DateTimeImmutable, 3: RequestParamMap, 4: string}|null */
    private ?array $access = null;

    public function __construct(
        private readonly YudaoConfig $config,
        private readonly App $app,
    ) {}

    public function handle(HttpRequest $request, \Closure $next): Response
    {
        $this->request = $request;
        $begin = $this->config->now();
        $uri = ApiLogs::requestUri($request);
        if (!$this->config->accessLogEnable || !ApiLogs::isApiUri($uri)) {
            return $next($request);
        }
        $params = ApiLogs::params($request);
        $body = ApiLogs::jsonBody($request);
        $response = $next($request);
        $this->access = [$uri, $begin, $this->config->now(), $params, $body];

        return $response;
    }

    /**
     * 响应发出后写入错误日志与访问日志（与 Java 一样，错误日志先于访问日志产生）。
     */
    public function end(Response $response): void
    {
        $request = $this->request ?? $this->app->make('request');
        $access = $this->access;
        $this->request = null;
        $this->access = null;
        if (!$request instanceof HttpRequest) {
            return;
        }
        $error = $request->context()->apiErrorLog;
        if ($error !== null) {
            $this->write(static fn(ApiLogWriter $writer) => $writer->createApiErrorLog($error()), '写入 API 错误日志失败');
        }
        if ($access !== null) {
            $this->write(function (ApiLogWriter $writer) use ($request, $response, $access): void {
                $record = $this->accessRecord($request, $response, ...$access);
                if ($record !== null) {
                    $writer->createApiAccessLog($record);
                }
            }, '写入 API 访问日志失败');
        }
    }

    /**
     * @param \Closure(ApiLogWriter): void $write
     */
    private function write(\Closure $write, string $message): void
    {
        try {
            $writer = $this->app->make(ApiLogWriter::class);
            assert($writer instanceof ApiLogWriter);
            $write($writer);
        } catch (\Throwable $e) {
            $logger = $this->app->make(LoggerInterface::class);
            assert($logger instanceof LoggerInterface);
            // 只记异常类型，不带消息（消息里有整条 SQL 与参数值）
            $logger->error($message, ['exception' => $e::class]);
        }
    }

    private function accessRecord(
        HttpRequest $request,
        Response $response,
        string $uri,
        \DateTimeImmutable $begin,
        \DateTimeImmutable $end,
        RequestParamMap $params,
        string $body,
    ): ?ApiAccessLogRecord {
        $context = $request->context();
        $route = $context->apiRoute;
        if ($route !== null && $route->disabled) {
            return null;
        }
        [$userId, $userType] = ApiLogs::userIdAndType($request);
        [$resultCode, $resultMsg] = $context->mvcResponse ? self::result($response->getContent()) : [0, ''];
        $requestParams = $route !== null && $route->requestDisabled
            ? null
            : $params->accessRequestParams($body, ApiLogs::sanitizeKeys($request));
        $user = $context->loginUser;
        $tenantId = $user !== null && $user->isVisiting() ? $user->tenantId : $context->tenantId;

        return new ApiAccessLogRecord(
            $userId,
            $userType,
            $request->method(),
            $uri,
            $requestParams,
            ClientInfo::ip($request),
            ClientInfo::userAgent($request),
            $route === null || $route->module === '' ? null : $route->module,
            $route === null || $route->name === '' ? null : $route->name,
            $route?->operateTypeOf($request->method()),
            $begin,
            $end,
            self::millisBetween($begin, $end),
            $resultCode,
            $resultMsg,
            $tenantId ?? 0,
        );
    }

    /**
     * GlobalResponseBodyHandler 记下的 CommonResult（Responses 按 code、data、msg 的顺序输出）：响应体是带整数 code 的
     * JSON 对象时取 code、msg，其它响应（导出文件、图片等不经 CommonResult 的）记 0 与空串。
     *
     * @return array{0: int, 1: string}
     */
    public static function result(string $content): array
    {
        if (preg_match('/\A\{"code":(-?\d{1,10}),/', $content, $code) !== 1) {
            return [0, ''];
        }
        if (strlen($content) > self::RESULT_DECODE_MAX_BYTES) {
            // 大响应（分页列表等）只看结尾的 msg：成功响应的 msg 是空串
            return [(int) $code[1], str_ends_with($content, ',"msg":""}') ? '' : self::tailMsg($content)];
        }
        $decoded = json_decode($content, true);
        if (!is_array($decoded) || !is_int($decoded['code'] ?? null)) {
            return [0, ''];
        }
        $msg = $decoded['msg'] ?? '';

        return [$decoded['code'], is_string($msg) ? $msg : ''];
    }

    private static function tailMsg(string $content): string
    {
        $tail = substr($content, -self::RESULT_DECODE_MAX_BYTES);
        $at = strrpos($tail, ',"msg":"');
        if ($at === false) {
            return '';
        }
        $msg = json_decode(substr($tail, $at + 7, -1));

        return is_string($msg) ? $msg : '';
    }

    /**
     * LocalDateTimeUtil.between(begin, end, MILLIS)：整毫秒，向零截断。
     */
    private static function millisBetween(\DateTimeImmutable $begin, \DateTimeImmutable $end): int
    {
        $micros = ($end->getTimestamp() - $begin->getTimestamp()) * 1_000_000 + (int) $end->format('u') - (int) $begin->format('u');

        return intdiv($micros, 1000);
    }
}
