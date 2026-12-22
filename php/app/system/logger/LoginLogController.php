<?php

declare(strict_types=1);

namespace app\system\logger;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\dict\DictLookup;
use app\framework\excel\DictConvert;
use app\framework\excel\ExcelResponses;
use app\framework\excel\MixedCells;
use app\framework\excel\Sheet;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\PageParam;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\system\enums\DictTypes;
use OpenApi\Attributes as OA;
use think\Response;

final class LoginLogController
{
    public function __construct(
        private readonly LoginLogService $service,
        private readonly YudaoConfig $config,
        private readonly DictLookup $dicts,
    ) {}

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(LoginLogService::class)]
    public function getLoginLog(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');

        return Responses::success($this->service->getLoginLog(WebSecurity::tenantScope($request), $id));
    }

    /**
     * `@Valid LoginLogPageReqVO`。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userIp', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'username', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'boolean'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(LoginLogService::class, page: true)]
    public function pageLoginLog(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $userIp = $binder->string('userIp');
        $username = $binder->string('username');
        $status = $binder->bool('status');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        [$total, $rows] = $this->service->getLoginLogPage(
            WebSecurity::tenantScope($request),
            $page,
            $userIp,
            $username,
            $status,
            $createTime,
        );

        return Responses::success(PageResult::of($total, $rows, static fn(array $row): array => $row));
    }

    /**
     * LoginLogController#exportLoginLog：登录日志.xls，工作表「数据列表」；`@Valid LoginLogPageReqVO`，pageSize 取
     * PAGE_SIZE_NONE 查全部。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userIp', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'username', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'boolean'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function exportLoginLog(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $binder->page(true);
        $userIp = $binder->string('userIp');
        $username = $binder->string('username');
        $status = $binder->bool('status');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        [, $rows] = $this->service->getLoginLogPage(
            WebSecurity::tenantScope($request),
            new PageParam(1, PageParam::PAGE_SIZE_NONE),
            $userIp,
            $username,
            $status,
            $createTime,
        );
        $sheet = new Sheet('数据列表', ['日志主键', '日志类型', '用户账号', '登录结果', '登录 IP', '浏览器 UA', '登录时间']);
        foreach ($rows as $row) {
            $sheet->add(
                MixedCells::long($row['id']),
                DictConvert::cell($this->dicts, DictTypes::LOGIN_TYPE, MixedCells::dictValue($row['logType'])),
                MixedCells::text($row['username']),
                DictConvert::cell($this->dicts, DictTypes::LOGIN_RESULT, MixedCells::dictValue($row['result'])),
                MixedCells::text($row['userIp']),
                MixedCells::text($row['userAgent']),
                MixedCells::dateTime($row['createTime']),
            );
        }

        return ExcelResponses::write('登录日志.xls', $sheet);
    }
}
