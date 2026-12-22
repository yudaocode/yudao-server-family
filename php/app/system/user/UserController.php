<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\common\enums\CommonStatus;
use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\dict\DictLookup;
use app\framework\excel\Cell;
use app\framework\excel\DictConvert;
use app\framework\excel\ExcelResponses;
use app\framework\excel\Sheet;
use app\framework\operatelog\OperateLogRequest;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\PageParam;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\system\dict\DictDataService;
use app\system\enums\DictTypes;
use OpenApi\Attributes as OA;
use think\Response;

final class UserController
{
    private const string DICT_TYPE_COMMON_STATUS = 'common_status';

    public function __construct(
        private readonly AdminUserManageService $service,
        private readonly DictDataService $dicts,
        private readonly YudaoConfig $config,
        private readonly DictLookup $dictLookup,
    ) {}

    #[RequestVO(UserSaveReqVO::class, required: ['username'])]
    #[ResponseVO('int')]
    public function createUser(HttpRequest $request): Response
    {
        $req = UserSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->createUser(OperateLogRequest::of($request), $tenant, WebSecurity::dataPermission($request), $req));
    }

    #[RequestVO(UserSaveReqVO::class, required: ['username'])]
    #[ResponseVO('bool')]
    public function updateUser(HttpRequest $request): Response
    {
        $req = UserSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateUser(OperateLogRequest::of($request), $tenant, WebSecurity::dataPermission($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteUser(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteUser(OperateLogRequest::of($request), $tenant, WebSecurity::dataPermission($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteUserList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteUserList(WebSecurity::operator($request), $tenant, WebSecurity::dataPermission($request), $ids);

        return Responses::success(true);
    }

    #[RequestVO(UserUpdatePasswordReqVO::class)]
    #[ResponseVO('bool')]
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
    #[RequestVO(UserUpdateStatusReqVO::class)]
    #[ResponseVO('bool')]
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
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'username', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'mobile', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[OA\Parameter(name: 'deptId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'roleId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(AdminUserDO::class, page: true)]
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
     * UserController#exportUserList：用户数据.xls，工作表「数据」；UserPageReqVO（@Validated），数据权限同分页接口，pageSize 取
     * PAGE_SIZE_NONE 查全部。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'username', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'mobile', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[OA\Parameter(name: 'deptId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'roleId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function exportUserList(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $binder->page(true);
        $username = $binder->string('username');
        $mobile = $binder->string('mobile');
        $status = $binder->int('status');
        $createTime = $binder->timeRange('createTime');
        $deptId = $binder->long('deptId');
        $roleId = $binder->long('roleId');
        $binder->check();
        $tenant = WebSecurity::tenantScope($request);
        $data = WebSecurity::dataPermission($request);
        [, $rows] = $this->service->getUserPage($tenant, $data, new PageParam(1, PageParam::PAGE_SIZE_NONE), $username, $mobile, $status, $createTime, $deptId, $roleId);
        $deptNames = $this->service->getDeptNames($tenant, $data, $rows);
        $sheet = new Sheet('数据', ['用户编号', '用户名称', '用户昵称', '部门名称', '用户邮箱', '手机号码', '用户性别', '帐号状态', '最后登录IP', '最后登录时间']);
        foreach ($rows as $user) {
            $sheet->add(
                Cell::long($user->id),
                Cell::text($user->username),
                Cell::text($user->nickname),
                Cell::text($user->deptId === null ? null : ($deptNames[$user->deptId] ?? null)),
                Cell::text($user->email),
                Cell::text($user->mobile),
                DictConvert::cell($this->dictLookup, DictTypes::USER_SEX, $user->sex),
                DictConvert::cell($this->dictLookup, DictTypes::COMMON_STATUS, $user->status),
                Cell::text($user->loginIp),
                Cell::dateTime($user->loginDate),
            );
        }

        return ExcelResponses::write('用户数据.xls', $sheet);
    }

    /**
     * null 成员按 `IN (NULL)` 匹配不到行。
     */
    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO(AdminUserDO::class, list: true)]
    public function getUserList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $data = WebSecurity::dataPermission($request);
        $rows = $this->service->getUserList($tenant, $data, $ids->values);
        $deptNames = $this->service->getDeptNames($tenant, $data, $rows);

        return Responses::success(array_map(static fn(AdminUserDO $user): array => $user->toRespVO($deptNames), $rows));
    }

    #[OA\Parameter(name: 'deptId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(AdminUserDO::class, 'toSimpleRespVO', list: true)]
    public function getSimpleUserList(HttpRequest $request): Response
    {
        $deptId = $request->parameters()->optionalLong('deptId');
        $tenant = WebSecurity::tenantScope($request);
        $data = WebSecurity::dataPermission($request);
        $rows = $this->service->getUserListByStatus($tenant, $data, CommonStatus::ENABLE, $deptId);
        $deptNames = $this->service->getDeptNames($tenant, $data, $rows);

        return Responses::success(array_map(static fn(AdminUserDO $user): array => $user->toSimpleRespVO($deptNames), $rows));
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(AdminUserDO::class)]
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

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(AdminUserDO::class, 'toSimpleRespVO')]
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
    #[OA\Parameter(name: 'nickname', in: 'query', required: true, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO(AdminUserDO::class, 'toSimpleRespVO', list: true)]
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
