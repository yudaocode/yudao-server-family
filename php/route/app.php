<?php

declare(strict_types=1);

// 显式路由：每条路由登记 Java 的路径、方法、权限码（@PreAuthorize）与免登录、忽略租户标记。
// 管理端前缀 /admin-api；GET 路由同时登记 HEAD；未匹配的路由与方法不匹配由 RouteTable 统一处理。
// 路由按模块分在同目录的 system.php、infra.php，各自返回登记函数，这里按顺序调用（登记顺序同拆分前）；
// ThinkPHP 也会直接加载这两个文件，只得到返回的函数，不会重复登记。

use app\framework\config\YudaoConfig;
use app\framework\web\Access;
use app\framework\web\middleware\Guard;
use app\framework\web\OpenApiDocument;
use app\framework\web\RouteTable;
use think\Container;
use think\Route;

$admin = new RouteTable('/admin-api');
$app = new RouteTable('/app-api');
foreach (['system', 'infra'] as $module) {
    $register = require __DIR__ . '/' . $module . '.php';
    assert($register instanceof Closure);
    $register($admin, $app);
}

$route = Container::getInstance()->make(Route::class);
assert($route instanceof Route);
// 未匹配路由的处理只有一个：$app 并入 $admin 后一起登记，404、405 按两张表的全部路由判断
$admin->addAll($app);
$config = Container::getInstance()->make(YudaoConfig::class);
assert($config instanceof YudaoConfig);
if ($config->openapiEnable) {
    $route->get('v3/api-docs', static function () use ($admin, $config): \think\Response {
        $document = OpenApiDocument::create($admin, $config->sseEnable, $config->webSocketEnable);

        return \think\Response::create($document->toJson(JSON_UNESCAPED_UNICODE | JSON_THROW_ON_ERROR))->contentType('application/json');
    })->middleware(Guard::class, Access::permitAllTenantIgnore())->completeMatch(true);
}
$admin->register($route);
