<?php

declare(strict_types=1);

namespace app\framework\web;

use app\framework\apilog\ApiErrorLogRecord;
use app\framework\apilog\ApiRoute;
use app\framework\datapermission\DataPermissionScope;
use app\framework\security\LoginUser;
use app\framework\security\SecurityBackend;

/**
 * 当前请求的登录用户与租户（Java TenantContextHolder + SecurityContextHolder 的请求级状态）。
 * 挂在请求对象上，随请求结束释放，不放进静态属性（php/AGENTS.md 第 5 节）。
 */
final class RequestContext
{
    public ?LoginUser $loginUser = null;

    /** 当前租户：tenant-id 请求头，已登录未传时取用户的租户，切换租户后为目标租户。 */
    public ?int $tenantId = null;

    /** 路由是否忽略租户（@TenantIgnore）。 */
    public bool $tenantIgnore = false;

    /**
     * 待判定的权限码（@PreAuthorize）：Spring MVC 先解析、校验参数，再进方法拦截，所以推迟到 Controller 取完参数后判定。
     *
     * @var list<string>|null
     */
    public ?array $pendingPermissions = null;

    /** Controller 抛出的异常已转成错误响应（Guard 据此区分“没判定权限码就正常返回”与“取参失败”）。 */
    public bool $exceptionRendered = false;

    public ?SecurityBackend $backend = null;

    /** 本请求的部门数据权限，第一次用到时计算（Java 缓存在 LoginUser 的 context）。 */
    public ?DataPermissionScope $dataPermission = null;

    /**
     * 匹配到的处理器在访问日志里的元数据（ApiAccessLogInterceptor 设置的 HANDLER_METHOD）：过滤器阶段结束（未登录、
     * 租户校验失败）与没有匹配到路由时为 null。
     */
    public ?ApiRoute $apiRoute = null;

    /**
     * 响应经 Spring MVC 写出（处理器、拦截器、404/405 与 GlobalExceptionHandler，GlobalResponseBodyHandler 会设置
     * common_result）：访问日志据此取响应的结果码；过滤器直接写出的错误响应为 false，结果码记 0、提示记空串。
     */
    public bool $mvcResponse = false;

    /**
     * 系统异常时待写入的 API 错误日志（GlobalExceptionHandler#createExceptionLog）：异常、用户与租户在异常处理时取定，
     * 请求参数在响应发出后才生成（大请求体的脱敏不占用请求的内存与耗时）。
     *
     * @var (\Closure(): ApiErrorLogRecord)|null
     */
    public ?\Closure $apiErrorLog = null;
}
