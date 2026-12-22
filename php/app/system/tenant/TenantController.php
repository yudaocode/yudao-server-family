<?php

declare(strict_types=1);

namespace app\system\tenant;

use app\framework\common\enums\CommonStatus;
use app\framework\common\exception\ServiceException;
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
use app\system\enums\DictTypes;
use OpenApi\Attributes as OA;
use think\Response;

/**
 * 租户表是 @TenantIgnore：管理接口取完参数后只判定权限码（WebSecurity::authorize），不取租户作用域。
 */
final class TenantController
{
    /** TenantController#getTenantByWebsite 的 @Pattern。 */
    private const string WEBSITE_PATTERN = '/^[a-zA-Z0-9.-]+(:[0-9]{1,5})?\z/';

    public function __construct(
        private readonly TenantService $service,
        private readonly TenantManageService $manage,
        private readonly YudaoConfig $config,
        private readonly DictLookup $dicts,
    ) {}

    #[OA\Parameter(name: 'name', in: 'query', required: true, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO('int')]
    public function getTenantIdByName(HttpRequest $request): Response
    {
        $name = $request->parameters()->requiredString('name');
        $tenant = $this->service->getTenantByName($name);

        return Responses::success($tenant?->id);
    }

    #[ResponseVO(self::class, 'toLoginRespVO', list: true)]
    public function getTenantSimpleList(HttpRequest $request): Response
    {
        $list = array_map(
            static fn(TenantDO $tenant): array => self::toLoginRespVO($tenant),
            $this->service->getTenantListByStatus(CommonStatus::ENABLE),
        );

        return Responses::success($list);
    }

    #[OA\Parameter(name: 'website', in: 'query', required: true, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO(self::class, 'toLoginRespVO')]
    public function getTenantByWebsite(HttpRequest $request): Response
    {
        $tenant = $this->enabledTenantByWebsite($request);

        return Responses::success($tenant === null ? null : self::toLoginRespVO($tenant));
    }

    /** AppTenantRespVO 只包含编号和租户名。 */
    #[OA\Parameter(name: 'website', in: 'query', required: true, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO('array{id: int, name: string}')]
    public function getAppTenantByWebsite(HttpRequest $request): Response
    {
        $tenant = $this->enabledTenantByWebsite($request);

        return Responses::success($tenant === null ? null : ['id' => $tenant->id, 'name' => $tenant->name]);
    }

    private function enabledTenantByWebsite(HttpRequest $request): ?TenantDO
    {
        $website = $request->parameters()->requiredString('website');
        if (preg_match(self::WEBSITE_PATTERN, $website) !== 1) {
            throw ServiceException::invalidParam('网站域名格式不正确');
        }
        $tenant = $this->service->getTenantByWebsite($website);

        return $tenant?->status === CommonStatus::DISABLE ? null : $tenant;
    }

    #[RequestVO(TenantSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createTenant(HttpRequest $request): Response
    {
        $req = TenantSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->manage->createTenant(OperateLogRequest::of($request), $req));
    }

    #[RequestVO(TenantSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateTenant(HttpRequest $request): Response
    {
        $req = TenantSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->manage->updateTenant(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteTenant(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->manage->deleteTenant(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteTenantList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->manage->deleteTenantList(WebSecurity::operator($request), $ids);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(TenantDO::class)]
    public function getTenant(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->manage->getTenant($id)?->toRespVO());
    }

    /**
     * TenantPageReqVO 带 @Valid：分页参数校验。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'contactName', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'contactMobile', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(TenantDO::class, page: true)]
    public function getTenantPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $name = $binder->string('name');
        $contactName = $binder->string('contactName');
        $contactMobile = $binder->string('contactMobile');
        $status = $binder->int('status');
        $createTime = $binder->timeRange('createTime', QueryBinder::FORMAT_FIRST);
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->manage->getTenantPage($page, $name, $contactName, $contactMobile, $status, $createTime);

        return Responses::success(PageResult::of($total, $rows, static fn(TenantDO $tenant): array => $tenant->toRespVO()));
    }

    /**
     * TenantRespVO：登录前接口只填 id、name，其余字段照 Java 输出 null。
     *
     * @return array{
     *     id: int, name: string, contactName: null, contactMobile: null, status: null, websites: null,
     *     packageId: null, expireTime: null, accountCount: null, createTime: null,
     * }
     */
    private static function toLoginRespVO(TenantDO $tenant): array
    {
        return [
            'id' => $tenant->id,
            'name' => $tenant->name,
            'contactName' => null,
            'contactMobile' => null,
            'status' => null,
            'websites' => null,
            'packageId' => null,
            'expireTime' => null,
            'accountCount' => null,
            'createTime' => null,
        ];
    }

    /**
     * 租户.xls，工作表「数据」；TenantPageReqVO（@Valid），pageSize 取 PAGE_SIZE_NONE 查全部。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'contactName', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'contactMobile', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function exportTenantExcel(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $binder->page(true);
        $name = $binder->string('name');
        $contactName = $binder->string('contactName');
        $contactMobile = $binder->string('contactMobile');
        $status = $binder->int('status');
        $createTime = $binder->timeRange('createTime', QueryBinder::FORMAT_FIRST);
        $binder->check();
        WebSecurity::authorize($request);
        [, $rows] = $this->manage->getTenantPage(new PageParam(1, PageParam::PAGE_SIZE_NONE), $name, $contactName, $contactMobile, $status, $createTime);
        $sheet = new Sheet('数据', ['租户编号', '租户名', '联系人', '联系手机', '状态', '创建时间']);
        foreach ($rows as $tenant) {
            $sheet->add(
                Cell::long($tenant->id),
                Cell::text($tenant->name),
                Cell::text($tenant->contactName),
                Cell::text($tenant->contactMobile),
                DictConvert::cell($this->dicts, DictTypes::COMMON_STATUS, $tenant->status),
                Cell::dateTime($tenant->createTime),
            );
        }

        return ExcelResponses::write('租户.xls', $sheet);
    }
}
