<?php

declare(strict_types=1);

namespace app\system\permission\grant;

use app\framework\web\binding\LongList;
use app\framework\web\HttpRequest;
use app\framework\web\json\JsonBody;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\Validation;
use app\framework\web\WebSecurity;
use app\system\permission\role\RoleService;
use OpenApi\Attributes as OA;
use think\Response;

/**
 * PermissionController：角色菜单、角色数据权限、用户角色的分配。集合字段缺省为空集合（VO 的 `= Collections.emptySet()`
 * 兜底），显式 null 时为 null。
 */
final class PermissionController
{
    public function __construct(
        private readonly PermissionService $permissions,
        private readonly RoleService $roles,
    ) {}

    #[OA\Parameter(name: 'roleId', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('list<int>')]
    public function listRoleMenus(HttpRequest $request): Response
    {
        $roleId = $request->parameters()->requiredLong('roleId');

        return Responses::success($this->permissions->getRoleMenuIds(WebSecurity::tenantScope($request), $roleId));
    }

    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(required: ['roleId'], properties: [
        new OA\Property(property: 'roleId', type: 'integer', format: 'int64'),
        new OA\Property(property: 'menuIds', type: 'array', items: new OA\Items(type: 'integer', format: 'int64')),
    ], type: 'object')))]
    #[ResponseVO('bool')]
    public function assignRoleMenu(HttpRequest $request): Response
    {
        $body = $request->jsonBody();
        $data = JsonBody::bind($body, ['roleId' => 'long', 'menuIds' => 'longs']);
        Validation::check($data, ['roleId' => [Validation::notNull('角色编号不能为空')]]);
        $tenant = WebSecurity::tenantScope($request);
        $this->permissions->assignRoleMenuInTenant($tenant, WebSecurity::operator($request), (int) $data['roleId'], self::set($body, 'menuIds', $data['menuIds']));

        return Responses::success(true);
    }

    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(required: ['roleId', 'dataScope'], properties: [
        new OA\Property(property: 'roleId', type: 'integer', format: 'int64'),
        new OA\Property(property: 'dataScope', type: 'integer', enum: [1, 2, 3, 4, 5]),
        new OA\Property(property: 'dataScopeDeptIds', type: 'array', items: new OA\Items(type: 'integer', format: 'int64')),
    ], type: 'object')))]
    #[ResponseVO('bool')]
    public function assignRoleDataScope(HttpRequest $request): Response
    {
        $body = $request->jsonBody();
        $data = JsonBody::bind($body, ['roleId' => 'long', 'dataScope' => 'int', 'dataScopeDeptIds' => 'longs']);
        Validation::check($data, [
            'roleId' => [Validation::notNull('角色编号不能为空')],
            'dataScope' => [
                Validation::notNull('数据范围不能为空'),
                Validation::in([1, 2, 3, 4, 5], '数据范围必须是 [1, 2, 3, 4, 5]'),
            ],
        ]);
        $tenant = WebSecurity::tenantScope($request);
        $this->roles->updateRoleDataScope(
            WebSecurity::operator($request),
            $tenant,
            (int) $data['roleId'],
            (int) $data['dataScope'],
            self::set($body, 'dataScopeDeptIds', $data['dataScopeDeptIds']),
        );

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'userId', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('list<int>')]
    public function listUserRoles(HttpRequest $request): Response
    {
        $userId = $request->parameters()->requiredLong('userId');

        return Responses::success($this->permissions->getUserRoleIds(WebSecurity::tenantScope($request), $userId));
    }

    /**
     * roleIds 显式为 null 时按空集合（PermissionServiceImpl#assignUserRole 用 CollUtil.emptyIfNull），即收回全部角色。
     */
    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(required: ['userId'], properties: [
        new OA\Property(property: 'userId', type: 'integer', format: 'int64'),
        new OA\Property(property: 'roleIds', type: 'array', items: new OA\Items(type: 'integer', format: 'int64')),
    ], type: 'object')))]
    #[ResponseVO('bool')]
    public function assignUserRole(HttpRequest $request): Response
    {
        $body = $request->jsonBody();
        $data = JsonBody::bind($body, ['userId' => 'long', 'roleIds' => 'longs']);
        Validation::check($data, ['userId' => [Validation::notNull('用户编号不能为空')]]);
        $tenant = WebSecurity::tenantScope($request);
        $roleIds = self::set($body, 'roleIds', $data['roleIds']) ?? new LongList([]);
        $this->permissions->assignAdminUserRole($tenant, WebSecurity::operator($request), (int) $data['userId'], $roleIds);

        return Responses::success(true);
    }

    /**
     * 缺省时为空集合，显式 null 时为 null。
     */
    private static function set(\stdClass $body, string $name, mixed $value): ?LongList
    {
        if (!property_exists($body, $name)) {
            return new LongList([]);
        }

        return $value instanceof LongList ? $value : null;
    }
}
