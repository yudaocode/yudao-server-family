<?php

declare(strict_types=1);

namespace app\infra\config;

use app\framework\common\exception\ServiceException;
use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use app\infra\enums\ErrorCode;
use think\Response;

/**
 * infra_config 不带租户，这里只判定权限码（WebSecurity::authorize），不取租户作用域。
 */
final class ConfigController
{
    public function __construct(
        private readonly ConfigService $service,
        private readonly YudaoConfig $config,
    ) {}

    public function createConfig(HttpRequest $request): Response
    {
        $req = ConfigSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createConfig(WebSecurity::operator($request), $req));
    }

    public function updateConfig(HttpRequest $request): Response
    {
        $req = ConfigSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateConfig(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    public function deleteConfig(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteConfig(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    public function deleteConfigList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteConfigList(WebSecurity::operator($request), $ids);

        return Responses::success(true);
    }

    public function getConfig(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getConfig($id)?->toRespVO());
    }

    /**
     * ConfigController#getConfigKey：只需登录；不存在返回 null，不可见的配置不返回给前端。
     */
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
}
