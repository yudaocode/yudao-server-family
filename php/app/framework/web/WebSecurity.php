<?php

declare(strict_types=1);

namespace app\framework\web;

use app\framework\apilog\ApiRoute;
use app\framework\common\enums\UserType;
use app\framework\common\exception\GlobalErrorCode;
use app\framework\common\exception\ServiceException;
use app\framework\datapermission\DataPermissionScope;
use app\framework\security\Authorization;
use app\framework\security\LoginUser;
use app\framework\security\SecurityBackend;
use app\framework\tenant\TenantScope;
use Psr\Log\LoggerInterface;

/**
 * 认证与租户守卫，按 Java 的处理顺序：
 * TenantContextWebFilter + TokenAuthenticationFilter（authenticate）→ Spring Security 登录要求（401）→
 * TenantSecurityWebFilter（越权 403、未传租户 400、租户无效按业务错误）→ TenantVisitContextInterceptor（切换租户）→
 * 参数解析与校验 → @PreAuthorize（authorize，403）。
 */
final class WebSecurity
{
    /** yudao.tenant.ignore-visit-urls：`/admin-api/system/user/profile/**`、`/admin-api/system/auth/**`（含前缀本身）。 */
    private const array IGNORE_VISIT_PREFIXES = ['/admin-api/system/user/profile', '/admin-api/system/auth'];

    public function __construct(
        private readonly SecurityBackend $backend,
        private readonly LoggerInterface $logger,
    ) {}

    /**
     * 解析 tenant-id 请求头与访问令牌；令牌无效时按匿名处理，管理端只接受管理员令牌（WebFrameworkUtils#getLoginUserType
     * 按路径前缀推断用户类型，不符时 AccessDeniedException）。返回非 null 时请求就此结束。
     */
    public function authenticate(HttpRequest $request): ?\think\Response
    {
        $context = $request->context();
        $context->backend = $this->backend;
        $context->tenantId = self::headerLong($request, Authorization::TENANT_ID_HEADER);
        $token = self::obtainAuthorization($request);
        if ($token === '') {
            return null;
        }
        try {
            $user = $this->backend->checkAccessToken($token);
        } catch (ServiceException) {
            // 令牌不存在或过期：免登录接口照常访问，受保护接口由守卫返回 401
            return null;
        }
        $expected = self::expectedUserType($request->requestPath());
        if ($expected !== null && $user->userType !== $expected) {
            return self::failure(GlobalErrorCode::forbidden()->code, GlobalErrorCode::forbidden()->msg);
        }
        $context->loginUser = $user;

        return null;
    }

    /**
     * 路由守卫：登录要求 → 租户校验 → 切换租户 → 登记待判定的权限码。返回非 null 时请求就此结束。
     */
    public function guard(HttpRequest $request, Access $access): ?\think\Response
    {
        $context = $request->context();
        $user = $context->loginUser;
        if (!$access->permitAll && $user === null) {
            return self::unauthorized();
        }
        $failure = $this->checkTenant($request, $user, $access->tenantIgnore);
        if ($failure !== null) {
            return $failure;
        }
        self::checkMultipart($request);
        // 找到处理器：ApiAccessLogInterceptor 先于 TenantVisitContextInterceptor（自动配置按类名排序），切换租户失败时
        // 访问日志已有处理器信息；之后的响应都经 Spring MVC 写出
        $context->apiRoute = ApiRoute::lookup($request->method(), $request->requestPath()) ?? new ApiRoute('', '');
        $context->mvcResponse = true;
        if ($user !== null) {
            $this->visitTenant($request, $user);
            $user = $context->loginUser;
        }
        if ($access->permissions !== [] && $user !== null && !$user->isVisiting()) {
            $context->pendingPermissions = $access->permissions;
        }

        return null;
    }

    /**
     * 未匹配的路由：未登录 401；已登录时 API 路径先过租户守卫，所有路径都过切换租户，最后 404。
     */
    public function noRoute(HttpRequest $request, bool $tenantIgnorePath): \think\Response
    {
        $user = $request->context()->loginUser;
        if ($user === null) {
            return self::unauthorized();
        }
        if (self::isApiPath($request->requestPath())) {
            $failure = $this->checkTenant($request, $user, $tenantIgnorePath);
            if ($failure !== null) {
                return $failure;
            }
        }
        self::checkMultipart($request);
        $request->context()->mvcResponse = true;
        $this->visitTenant($request, $user);

        return Responses::error(404, '请求地址不存在:' . self::resourcePath($request->requestPath()));
    }

    /**
     * NoResourceFoundException 的资源路径：静态资源映射 `/**` 的 PathPattern#extractPathWithinPattern，去掉首尾的 `/`、
     * 连续的 `/` 合成一个（Java 实跑：带尾斜杠的路径报不带尾斜杠的资源路径，共用 E2E test_trailing_slash_and_non_api_visit）。
     */
    private static function resourcePath(string $path): string
    {
        return trim((string) preg_replace('#/{2,}#', '/', $path), '/');
    }

    /**
     * 方法不匹配：未登录 401（模块按路径放行的路径除外，如文件下载的匿名 POST）；API 路径先过租户守卫，再 405（不做切换
     * 租户的校验）。
     */
    public function noMethod(HttpRequest $request, bool $tenantIgnorePath, bool $pathPermitAll = false): \think\Response
    {
        $user = $request->context()->loginUser;
        if ($user === null && !$pathPermitAll) {
            return self::unauthorized();
        }
        if ($user !== null && self::isApiPath($request->requestPath())) {
            $failure = $this->checkTenant($request, $user, $tenantIgnorePath);
            if ($failure !== null) {
                return $failure;
            }
        }
        self::checkMultipart($request);
        $request->context()->mvcResponse = true;

        return Responses::error(405, "请求方法不正确:Request method '" . $request->method() . "' is not supported");
    }

    /**
     * 判定路由登记的权限码（@PreAuthorize），Controller 取完参数后调用；同一请求只判定一次。
     */
    public static function authorize(HttpRequest $request): void
    {
        $context = $request->context();
        $permissions = $context->pendingPermissions;
        if ($permissions === null) {
            return;
        }
        $context->pendingPermissions = null;
        $user = $context->loginUser;
        if ($user === null || $context->tenantId === null || $context->backend === null) {
            throw ServiceException::of(GlobalErrorCode::forbidden());
        }
        if (!$context->backend->hasAnyPermissions($user, $context->tenantId, $permissions)) {
            throw ServiceException::of(GlobalErrorCode::forbidden());
        }
    }

    /**
     * 当前请求的租户作用域：@TenantIgnore 的路由为忽略租户；需要租户却没有时 400。会先判定权限码。
     */
    public static function tenantScope(HttpRequest $request): TenantScope
    {
        self::authorize($request);
        $context = $request->context();
        if ($context->tenantIgnore) {
            return TenantScope::ignore('@TenantIgnore 接口');
        }
        if ($context->tenantId === null) {
            throw ServiceException::raw(400, '请求的租户标识未传递，请进行排查');
        }

        return TenantScope::of($context->tenantId);
    }

    /**
     * 当前请求的部门数据权限（DeptDataPermissionRule#getExpression）：未登录、非管理员时规则不生效；正在访问其它租户
     * （visit-tenant-id）时跳过（skipPermissionCheck）；其余按当前租户查询登录用户的部门数据权限，同一请求只查一次，没有租户
     * 上下文时按系统异常。
     * 与 tenantScope 一样先判定路由登记的权限码。
     */
    public static function dataPermission(HttpRequest $request): DataPermissionScope
    {
        self::authorize($request);
        $context = $request->context();
        if ($context->dataPermission !== null) {
            return $context->dataPermission;
        }
        $user = $context->loginUser;

        return $context->dataPermission = match (true) {
            $user === null => DataPermissionScope::ignore('未登录，数据权限规则不生效'),
            $user->userType !== UserType::ADMIN => DataPermissionScope::ignore('非管理员，数据权限规则不生效'),
            $user->isVisiting() => DataPermissionScope::ignore('跨租户访问 skipPermissionCheck'),
            $context->backend === null || $context->tenantId === null => throw new \RuntimeException('没有租户上下文，不能判断数据范围'),
            default => DataPermissionScope::of($user->id, $context->backend->getDeptDataPermission($user, $context->tenantId)),
        };
    }

    /**
     * 当前登录用户编号，作为 creator / updater（DefaultDBFieldHandler 取 SecurityFrameworkUtils.getLoginUserId）。
     */
    public static function operator(HttpRequest $request): ?int
    {
        return $request->context()->loginUser?->id;
    }

    public static function loginUser(HttpRequest $request): ?LoginUser
    {
        return $request->context()->loginUser;
    }

    /**
     * 访问令牌：Authorization 请求头优先，为空再取 token 参数（查询串或表单体）。
     */
    public static function obtainAuthorization(HttpRequest $request): string
    {
        $header = $request->headerValue(Authorization::TOKEN_HEADER);
        $parameter = $header === '' ? ($request->parameters()->first(Authorization::TOKEN_PARAMETER) ?? '') : '';

        return Authorization::obtain($header, $parameter);
    }

    /**
     * DispatcherServlet#checkMultipart：multipart/form-data 请求解析失败时，在过滤器（401、租户守卫）之后、查找处理器
     * （405、404、切换租户校验与访问日志的处理器信息）之前报错。错误经 GlobalExceptionHandler 写出，访问日志记真实的
     * 结果码；超限 400「上传文件过大，请调整后重试」，其它格式错误按系统异常（写错误日志，消息只有固定分类）。
     */
    private static function checkMultipart(HttpRequest $request): void
    {
        $failure = $request->multipartForm()?->failure();
        if ($failure !== null) {
            $request->context()->mvcResponse = true;

            throw $failure;
        }
    }

    private function checkTenant(HttpRequest $request, ?LoginUser $user, bool $ignore): ?\think\Response
    {
        $context = $request->context();
        if ($user !== null) {
            if ($context->tenantId === null) {
                $context->tenantId = $user->tenantId;
            } elseif ($context->tenantId !== $user->tenantId) {
                $this->logger->error('越权访问租户', [
                    'userTenant' => $user->tenantId, 'userId' => $user->id,
                    'tenantId' => $context->tenantId, 'path' => $request->requestPath(),
                ]);

                return self::failure(403, '您无权访问该租户的数据');
            }
        }
        if ($ignore) {
            $context->tenantIgnore = true;

            return null;
        }
        if ($context->tenantId === null) {
            $this->logger->error('未传递租户编号', ['path' => $request->requestPath()]);

            return self::failure(400, '请求的租户标识未传递，请进行排查');
        }
        try {
            $this->backend->validTenant($context->tenantId);
        } catch (ServiceException $e) {
            return self::failure($e->errorCode, $e->errorMsg);
        }

        return null;
    }

    /**
     * TenantVisitContextInterceptor#preHandle：visit-tenant-id 与当前租户不同、路径不在排除列表时，要求
     * system:tenant:visit，之后切换到目标租户并跳过权限码校验。与 Java 一样不校验目标租户是否存在、启用或过期。
     */
    private function visitTenant(HttpRequest $request, LoginUser $user): void
    {
        $context = $request->context();
        $visit = self::headerLong($request, Authorization::VISIT_TENANT_ID_HEADER);
        if ($visit === null || $visit === $context->tenantId || self::isIgnoreVisitPath($request->requestPath())) {
            return;
        }
        if ($context->tenantId === null) {
            throw new \RuntimeException('切换租户时 TenantContextHolder 不存在租户编号');
        }
        if (!$this->backend->hasAnyPermissions($user, $context->tenantId, [Authorization::VISIT_TENANT_PERMISSION])) {
            throw ServiceException::raw(403, '您无权切换租户');
        }
        $context->loginUser = $user->withVisitTenant($visit);
        $context->tenantId = $visit;
    }

    private static function unauthorized(): \think\Response
    {
        $error = GlobalErrorCode::unauthorized();

        return self::failure($error->code, $error->msg);
    }

    private static function failure(int $code, string $msg): \think\Response
    {
        return Responses::error($code, $msg);
    }

    /**
     * 租户请求头按 Java `NumberUtil.isNumber(值) ? Long.valueOf(值) : null` 解析十进制整数：可带一个正负号与前导零
     * （`01` 是 1）。小数、十六进制、指数写法与超出 long 的值，Java 在 Long.valueOf 处抛异常，这里按没有传处理。
     */
    public static function headerLong(HttpRequest $request, string $name): ?int
    {
        return self::parseLong($request->headerValue($name));
    }

    public static function parseLong(string $value): ?int
    {
        if (preg_match('/^([+-]?)0*(\d{1,19})\z/', $value, $matches) !== 1) {
            return null;
        }
        $number = filter_var($matches[1] . $matches[2], FILTER_VALIDATE_INT);
        if ($number === false && $matches[2] === '0') {
            return 0;
        }

        return $number === false ? null : $number;
    }

    public static function isIgnoreVisitPath(string $path): bool
    {
        foreach (self::IGNORE_VISIT_PREFIXES as $prefix) {
            if ($path === $prefix || str_starts_with($path, $prefix . '/')) {
                return true;
            }
        }

        return false;
    }

    private static function isApiPath(string $path): bool
    {
        return str_starts_with($path, '/admin-api') || str_starts_with($path, '/app-api');
    }

    private static function expectedUserType(string $path): ?int
    {
        return match (true) {
            str_starts_with($path, '/admin-api') => UserType::ADMIN,
            str_starts_with($path, '/app-api') => UserType::MEMBER,
            default => null,
        };
    }
}
