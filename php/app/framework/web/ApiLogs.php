<?php

declare(strict_types=1);

namespace app\framework\web;

use app\framework\apilog\ApiErrorLogRecord;
use app\framework\apilog\ApiException;
use app\framework\apilog\RequestParamMap;
use app\framework\apilog\SanitizeKeys;
use app\framework\security\LoginUser;
use app\framework\web\json\JsonBody;

/**
 * API 访问日志与错误日志从请求里取的列（Java ApiAccessLogFilter、GlobalExceptionHandler#buildExceptionLog）。
 */
final class ApiLogs
{
    /**
     * HttpServletRequest#getRequestURI：请求行里的路径，不含查询串、不解码；取不到时用 requestPath。
     */
    public static function requestUri(HttpRequest $request): string
    {
        $path = explode('?', (string) $request->server('REQUEST_URI'), 2)[0];

        return str_starts_with($path, '/') ? $path : $request->requestPath();
    }

    /**
     * ApiAccessLogFilter#shouldNotFilter：只记 /admin-api、/app-api 开头的请求（按 getRequestURI 判断）。
     */
    public static function isApiUri(string $uri): bool
    {
        return str_starts_with($uri, '/admin-api') || str_starts_with($uri, '/app-api');
    }

    /**
     * CacheRequestBodyFilter 缓存的 JSON 请求体（Content-Type 以 application/json 开头，不区分大小写）；其它请求、
     * 超出请求体上限时为空串（日志的 body 记 null）。
     */
    public static function jsonBody(HttpRequest $request): string
    {
        if (!str_starts_with(strtolower($request->headerValue('content-type')), 'application/json')) {
            return '';
        }
        $body = $request->rawBody();

        return strlen($body) > JsonBody::MAX_BYTES ? '' : $body;
    }

    /**
     * hutool getParamMap 得到的参数表（查询串与 POST 表单体）。
     */
    public static function params(HttpRequest $request): RequestParamMap
    {
        return RequestParamMap::of($request->parameters()->toArray());
    }

    /**
     * WebFrameworkUtils#getLoginUserId、getLoginUserType：令牌认证成功后的登录用户；匿名时用户编号为 0，类型按路径
     * 前缀（/admin-api 管理员、/app-api 会员，其它为 0）。
     *
     * @return array{0: int, 1: int}
     */
    public static function userIdAndType(HttpRequest $request): array
    {
        $user = $request->context()->loginUser;
        if ($user !== null) {
            return [$user->id, $user->userType];
        }
        $path = $request->requestPath();

        return [0, match (true) {
            str_starts_with($path, '/admin-api') => LoginUser::USER_TYPE_ADMIN,
            str_starts_with($path, '/app-api') => LoginUser::USER_TYPE_MEMBER,
            default => 0,
        }];
    }

    /**
     * 日志请求参数在默认敏感键之外再删的键：匹配到处理器后用其 @ApiAccessLog(sanitizeKeys)（已合入有意多删的键）；
     * 过滤器阶段提前结束或没有匹配到路由时只取有意多删的键。
     *
     * @return list<string>
     */
    public static function sanitizeKeys(HttpRequest $request): array
    {
        $route = $request->context()->apiRoute;

        return $route !== null ? $route->sanitizeKeys : SanitizeKeys::family($request->method(), $request->requestPath());
    }

    /**
     * GlobalExceptionHandler#createExceptionLog：系统异常（defaultExceptionHandler）时的错误日志，租户取当时的租户
     * （切换租户后是访问的租户），没有时为 0；creator 为当时的登录用户。异常列、用户与租户现在取定，请求参数在
     * 返回的函数被调用时（响应发出后）才生成。
     *
     * @return \Closure(): ApiErrorLogRecord
     */
    public static function errorRecord(HttpRequest $request, \Throwable $e, \DateTimeImmutable $now): \Closure
    {
        [$userId, $userType] = self::userIdAndType($request);
        $context = $request->context();
        $exception = ApiException::of($e);
        $operator = $context->loginUser?->id;
        $tenantId = $context->tenantId ?? 0;

        return static fn(): ApiErrorLogRecord => new ApiErrorLogRecord(
            $userId,
            $userType,
            $request->method(),
            self::requestUri($request),
            self::params($request)->errorRequestParams(self::jsonBody($request), self::sanitizeKeys($request)),
            ClientInfo::ip($request),
            ClientInfo::userAgent($request),
            $now,
            $exception,
            $operator,
            $tenantId,
        );
    }
}
