<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\common\enums\CommonStatus;
use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\operatelog\OperateLogRequest;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use app\system\dict\DictDataService;
use think\Response;

final class UserController
{
    private const string DICT_TYPE_COMMON_STATUS = 'common_status';

    public function __construct(
        private readonly AdminUserManageService $service,
        private readonly DictDataService $dicts,
        private readonly YudaoConfig $config,
    ) {}

    public function createUser(HttpRequest $request): Response
    {
        $req = UserSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->createUser(OperateLogRequest::of($request), $tenant, WebSecurity::dataPermission($request), $req));
    }

    public function updateUser(HttpRequest $request): Response
    {
        $req = UserSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateUser(OperateLogRequest::of($request), $tenant, WebSecurity::dataPermission($request), $req);

        return Responses::success(true);
    }

    public function deleteUser(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteUser(OperateLogRequest::of($request), $tenant, WebSecurity::dataPermission($request), $id);

        return Responses::success(true);
    }

    public function deleteUserList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteUserList(WebSecurity::operator($request), $tenant, WebSecurity::dataPermission($request), $ids);

        return Responses::success(true);
    }

    public function updateUserPassword(HttpRequest $request): Response
    {
        $req = UserUpdatePasswordReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateUserPassword(OperateLogRequest::of($request), $tenant, WebSecurity::dataPermission($request), $req->id, $req->password);

        return Responses::success(true);
    }

    /**
     * status 的 @InDict(common_status) 在 Bean Validation 阶段查字典，先于权限判定。
     */
    public function updateUserStatus(HttpRequest $request): Response
    {
        $req = UserUpdateStatusReqVO::fromJson($request->jsonBody());
        $this->dicts->validateInDict(self::DICT_TYPE_COMMON_STATUS, $req->status);
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateUserStatus(WebSecurity::operator($request), $tenant, WebSecurity::dataPermission($request), $req->id, $req->status);

        return Responses::success(true);
    }

    /**
     * UserPageReqVO 带 @Valid：分页参数校验。
     */
    public function getUserPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $username = $binder->string('username');
        $mobile = $binder->string('mobile');
        $status = $binder->int('status');
        $createTime = $binder->timeRange('createTime');
        $deptId = $binder->long('deptId');
        $roleId = $binder->long('roleId');
        $binder->check();
        $tenant = WebSecurity::tenantScope($request);
        $data = WebSecurity::dataPermission($request);
        [$total, $rows] = $this->service->getUserPage($tenant, $data, $page, $username, $mobile, $status, $createTime, $deptId, $roleId);
        $deptNames = $this->service->getDeptNames($tenant, $data, $rows);

        return Responses::success(PageResult::of($total, $rows, static fn(AdminUserDO $user): array => $user->toRespVO($deptNames)));
    }

    /**
     * null 成员按 `IN (NULL)` 匹配不到行。
     */
    public function getUserList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $data = WebSecurity::dataPermission($request);
        $rows = $this->service->getUserList($tenant, $data, $ids->values);
        $deptNames = $this->service->getDeptNames($tenant, $data, $rows);

        return Responses::success(array_map(static fn(AdminUserDO $user): array => $user->toRespVO($deptNames), $rows));
    }

    public function getSimpleUserList(HttpRequest $request): Response
    {
        $deptId = $request->parameters()->optionalLong('deptId');
        $tenant = WebSecurity::tenantScope($request);
        $data = WebSecurity::dataPermission($request);
        $rows = $this->service->getUserListByStatus($tenant, $data, CommonStatus::ENABLE, $deptId);
        $deptNames = $this->service->getDeptNames($tenant, $data, $rows);

        return Responses::success(array_map(static fn(AdminUserDO $user): array => $user->toSimpleRespVO($deptNames), $rows));
    }

    public function getUser(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $data = WebSecurity::dataPermission($request);
        $user = $this->service->getUser($tenant, $data, $id);
        if ($user === null) {
            return Responses::success(null);
        }

        return Responses::success($user->toRespVO($this->service->getDeptNames($tenant, $data, [$user])));
    }

    public function getSimpleUser(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $data = WebSecurity::dataPermission($request);
        $user = $this->service->getUser($tenant, $data, $id);
        if ($user === null) {
            return Responses::success(null);
        }

        return Responses::success($user->toSimpleRespVO($this->service->getDeptNames($tenant, $data, [$user])));
    }

    /**
     * 昵称为空白（StrUtil.isBlank）时返回空列表，否则去掉首尾空白（String#trim）后模糊匹配。
     */
    public function getSimpleUserListByNickname(HttpRequest $request): Response
    {
        $nickname = $request->parameters()->requiredString('nickname');
        $tenant = WebSecurity::tenantScope($request);
        $data = WebSecurity::dataPermission($request);
        if (AdminUserManageService::isBlank($nickname)) {
            return Responses::success([]);
        }
        $trimmed = trim($nickname, implode('', array_map('chr', range(0, 32))));
        $rows = $this->service->getUserListByNickname($tenant, $data, $trimmed);
        $deptNames = $this->service->getDeptNames($tenant, $data, $rows);

        return Responses::success(array_map(static fn(AdminUserDO $user): array => $user->toSimpleRespVO($deptNames), $rows));
    }
}
