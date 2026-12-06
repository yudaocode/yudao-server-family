<?php

declare(strict_types=1);

namespace app\framework\web;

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
}
