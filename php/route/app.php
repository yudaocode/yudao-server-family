<?php

declare(strict_types=1);

// 显式路由：每条路由登记 Java 的路径、方法、权限码（@PreAuthorize）与免登录、忽略租户标记。
// 管理端前缀 /admin-api；GET 路由同时登记 HEAD；未匹配的路由与方法不匹配由 RouteTable 统一处理。

use app\framework\web\Access;
use app\framework\web\RouteTable;
use app\infra\sse\SseController;
use app\system\auth\AuthController;
use app\system\captcha\CaptchaController;
use app\system\tenant\TenantController;
use think\Container;
use think\Route;

$admin = new RouteTable('/admin-api');

// system/auth：AuthController（类上没有 @TenantIgnore）
$admin->post('/system/auth/login', [AuthController::class, 'login'], Access::permitAll());
$admin->post('/system/auth/logout', [AuthController::class, 'logout'], Access::permitAll());
$admin->post('/system/auth/refresh-token', [AuthController::class, 'refreshToken'], Access::permitAll());
$admin->get('/system/auth/get-permission-info', [AuthController::class, 'getPermissionInfo'], Access::authenticated());

// system/captcha：CaptchaController（@PermitAll + @TenantIgnore）
$admin->post('/system/captcha/get', [CaptchaController::class, 'get'], Access::permitAllTenantIgnore());
$admin->post('/system/captcha/check', [CaptchaController::class, 'check'], Access::permitAllTenantIgnore());

// system/tenant：登录前的三个接口（@PermitAll + @TenantIgnore）
$admin->get('/system/tenant/get-id-by-name', [TenantController::class, 'getTenantIdByName'], Access::permitAllTenantIgnore());
$admin->get('/system/tenant/simple-list', [TenantController::class, 'getTenantSimpleList'], Access::permitAllTenantIgnore());
$admin->get('/system/tenant/get-by-website', [TenantController::class, 'getTenantByWebsite'], Access::permitAllTenantIgnore());

// infra/sse：SseController（get-config 只要求登录）。/infra/ws、/infra/sse/connect、/infra/sse/close 在 Workerman 网关
$admin->get('/infra/sse/get-config', [SseController::class, 'getConfig'], Access::authenticated());
$admin->post('/infra/sse/send-demo', [SseController::class, 'sendDemo'], Access::permission('infra:sse:send'));

$route = Container::getInstance()->make(Route::class);
assert($route instanceof Route);
$admin->register($route);
