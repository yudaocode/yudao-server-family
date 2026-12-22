<?php

declare(strict_types=1);

namespace app\infra\config;

use app\framework\common\exception\ServiceException;
use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\dict\DictLookup;
use app\framework\excel\Cell;
use app\framework\excel\DictConvert;
use app\framework\excel\ExcelResponses;
use app\framework\excel\Sheet;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\PageParam;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\infra\enums\DictTypes;
use app\infra\enums\ErrorCode;
use OpenApi\Attributes as OA;
use think\Response;

/**
 * infra_config 不带租户，这里只判定权限码（WebSecurity::authorize），不取租户作用域。
 */
final class ConfigController
{
    public function __construct(
        private readonly ConfigService $service,
        private readonly YudaoConfig $config,
        private readonly DictLookup $dicts,
    ) {}

    #[RequestVO(ConfigSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createConfig(HttpRequest $request): Response
    {
        $req = ConfigSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createConfig(WebSecurity::operator($request), $req));
    }

    #[RequestVO(ConfigSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateConfig(HttpRequest $request): Response
    {
        $req = ConfigSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateConfig(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteConfig(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteConfig(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteConfigList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteConfigList(WebSecurity::operator($request), $ids);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(ConfigDO::class)]
    public function getConfig(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getConfig($id)?->toRespVO());
    }

    /**
     * ConfigController#getConfigKey：只需登录；不存在返回 null，不可见的配置不返回给前端。
     */
    #[OA\Parameter(name: 'key', in: 'query', required: true, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO('string')]
    public function getConfigKey(HttpRequest $request): Response
    {
        $key = $request->parameters()->requiredString('key');
        $config = $this->service->getConfigByKey($key);
        if ($config === null) {
            return Responses::success(null);
        }
        if (!$config->visible) {
            throw ServiceException::of(ErrorCode::configGetValueErrorIfVisible());
        }

        return Responses::success($config->value);
    }

    /**
     * ConfigPageReqVO（@Valid）：name、key、type、createTime 与分页参数。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'key', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'type', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(ConfigDO::class, page: true)]
    public function getConfigPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $name = $binder->string('name');
        $key = $binder->string('key');
        $type = $binder->int('type');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getConfigPage($page, $name, $key, $type, $createTime);

        return Responses::success(PageResult::of($total, $rows, static fn(ConfigDO $config): array => $config->toRespVO()));
    }

    /**
     * ConfigController#exportConfig：参数配置.xls，工作表「数据」；ConfigPageReqVO 没有 @Valid，分页参数不校验；pageSize 取
     * PAGE_SIZE_NONE 查全部。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'key', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'type', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function exportConfig(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $binder->page(false);
        $name = $binder->string('name');
        $key = $binder->string('key');
        $type = $binder->int('type');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        WebSecurity::authorize($request);
        [, $rows] = $this->service->getConfigPage(new PageParam(1, PageParam::PAGE_SIZE_NONE), $name, $key, $type, $createTime);
        $sheet = new Sheet('数据', ['参数配置序号', '参数分类', '参数名称', '参数键名', '参数键值', '参数类型', '是否可见', '备注', '创建时间']);
        foreach ($rows as $config) {
            $sheet->add(
                Cell::long($config->id),
                Cell::text($config->category),
                Cell::text($config->name),
                Cell::text($config->configKey),
                Cell::text($config->value),
                DictConvert::cell($this->dicts, DictTypes::CONFIG_TYPE, $config->type),
                DictConvert::cell($this->dicts, DictTypes::BOOLEAN_STRING, $config->visible),
                Cell::text($config->remark),
                Cell::dateTime($config->createTime),
            );
        }

        return ExcelResponses::write('参数配置.xls', $sheet);
    }
}
