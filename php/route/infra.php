<?php

declare(strict_types=1);

// Infra 模块的显式路由：管理端 /admin-api/infra/*。
// 由 route/app.php 调用；ThinkPHP 也会直接加载本文件，只得到返回的函数，不会登记。

use app\framework\web\Access;
use app\framework\web\RouteTable;
use app\infra\codegen\CodegenController;
use app\infra\config\ConfigController;
use app\infra\datasource\DataSourceConfigController;
use app\infra\file\FileConfigController;
use app\infra\file\FileController;
use app\infra\job\JobController;
use app\infra\job\JobLogController;
use app\infra\logger\ApiAccessLogController;
use app\infra\logger\ApiErrorLogController;
use app\infra\redis\RedisController;
use app\infra\sse\SseController;

return static function (RouteTable $admin, RouteTable $app): void {
    // infra/config：ConfigController（get-value-by-key 只要求登录）
    $admin->post('/infra/config/create', [ConfigController::class, 'createConfig'], Access::permission('infra:config:create'));
    $admin->put('/infra/config/update', [ConfigController::class, 'updateConfig'], Access::permission('infra:config:update'));
    $admin->delete('/infra/config/delete', [ConfigController::class, 'deleteConfig'], Access::permission('infra:config:delete'));
    $admin->delete('/infra/config/delete-list', [ConfigController::class, 'deleteConfigList'], Access::permission('infra:config:delete'));
    $admin->get('/infra/config/get', [ConfigController::class, 'getConfig'], Access::permission('infra:config:query'));
    $admin->get('/infra/config/get-value-by-key', [ConfigController::class, 'getConfigKey'], Access::authenticated());
    $admin->get('/infra/config/page', [ConfigController::class, 'getConfigPage'], Access::permission('infra:config:query'));
    $admin->get('/infra/config/export-excel', [ConfigController::class, 'exportConfig'], Access::permission('infra:config:export'));

    // infra/codegen：CodegenController（代码生成的表 @TenantIgnore，请求仍按普通接口校验租户）
    $admin->get('/infra/codegen/db/table/list', [CodegenController::class, 'getDatabaseTableList'], Access::permission('infra:codegen:query'));
    $admin->get('/infra/codegen/table/list', [CodegenController::class, 'getCodegenTableList'], Access::permission('infra:codegen:query'));
    $admin->get('/infra/codegen/table/page', [CodegenController::class, 'getCodegenTablePage'], Access::permission('infra:codegen:query'));
    $admin->get('/infra/codegen/detail', [CodegenController::class, 'getCodegenDetail'], Access::permission('infra:codegen:query'));
    $admin->post('/infra/codegen/create-list', [CodegenController::class, 'createCodegenList'], Access::permission('infra:codegen:create'));
    $admin->put('/infra/codegen/update', [CodegenController::class, 'updateCodegen'], Access::permission('infra:codegen:update'));
    $admin->put('/infra/codegen/sync-from-db', [CodegenController::class, 'syncCodegenFromDB'], Access::permission('infra:codegen:update'));
    $admin->delete('/infra/codegen/delete', [CodegenController::class, 'deleteCodegen'], Access::permission('infra:codegen:delete'));
    $admin->delete('/infra/codegen/delete-list', [CodegenController::class, 'deleteCodegenList'], Access::permission('infra:codegen:delete'));
    $admin->get('/infra/codegen/preview', [CodegenController::class, 'previewCodegen'], Access::permission('infra:codegen:preview'));
    $admin->get('/infra/codegen/download', [CodegenController::class, 'downloadCodegen'], Access::permission('infra:codegen:download'));

    // infra/data-source-config：DataSourceConfigController（配置 @TenantIgnore 表，请求仍按普通接口校验租户）
    $admin->post('/infra/data-source-config/create', [DataSourceConfigController::class, 'createDataSourceConfig'], Access::permission('infra:data-source-config:create'));
    $admin->put('/infra/data-source-config/update', [DataSourceConfigController::class, 'updateDataSourceConfig'], Access::permission('infra:data-source-config:update'));
    $admin->delete('/infra/data-source-config/delete', [DataSourceConfigController::class, 'deleteDataSourceConfig'], Access::permission('infra:data-source-config:delete'));
    $admin->delete('/infra/data-source-config/delete-list', [DataSourceConfigController::class, 'deleteDataSourceConfigList'], Access::permission('infra:data-source-config:delete'));
    $admin->get('/infra/data-source-config/get', [DataSourceConfigController::class, 'getDataSourceConfig'], Access::permission('infra:data-source-config:query'));
    $admin->get('/infra/data-source-config/list', [DataSourceConfigController::class, 'getDataSourceConfigList'], Access::permission('infra:data-source-config:query'));

    // infra/file-config：FileConfigController
    $admin->post('/infra/file-config/create', [FileConfigController::class, 'createFileConfig'], Access::permission('infra:file-config:create'));
    $admin->put('/infra/file-config/update', [FileConfigController::class, 'updateFileConfig'], Access::permission('infra:file-config:update'));
    $admin->put('/infra/file-config/update-master', [FileConfigController::class, 'updateFileConfigMaster'], Access::permission('infra:file-config:update'));
    $admin->delete('/infra/file-config/delete', [FileConfigController::class, 'deleteFileConfig'], Access::permission('infra:file-config:delete'));
    $admin->delete('/infra/file-config/delete-list', [FileConfigController::class, 'deleteFileConfigList'], Access::permission('infra:file-config:delete'));
    $admin->get('/infra/file-config/get', [FileConfigController::class, 'getFileConfig'], Access::permission('infra:file-config:query'));
    $admin->get('/infra/file-config/page', [FileConfigController::class, 'getFileConfigPage'], Access::permission('infra:file-config:query'));
    $admin->get('/infra/file-config/test', [FileConfigController::class, 'testFileConfig'], Access::permission('infra:file-config:query'));

    // infra/file：FileController。下载 /{configId}/get/** 免登录、忽略租户（@PermitAll、@TenantIgnore），另按路径放行
    // （Infra SecurityConfiguration 的 /admin-api/infra/file/{configId}/get/** 不限方法），HEAD 同样免登录
    $admin->post('/infra/file/upload', [FileController::class, 'uploadFile'], Access::authenticated());
    $admin->get('/infra/file/presigned-url', [FileController::class, 'getFilePresignedUrl'], Access::authenticated());
    $admin->post('/infra/file/create', [FileController::class, 'createFile'], Access::authenticated());
    $admin->get('/infra/file/get', [FileController::class, 'getFile'], Access::permission('infra:file:query'));
    $admin->delete('/infra/file/delete', [FileController::class, 'deleteFile'], Access::permission('infra:file:delete'));
    $admin->delete('/infra/file/delete-list', [FileController::class, 'deleteFileList'], Access::permission('infra:file:delete'));
    $admin->get('/infra/file/{configId}/get/**', [FileController::class, 'getFileContent'], Access::pathPermitAllTenantIgnore());
    $admin->get('/infra/file/page', [FileController::class, 'getFilePage'], Access::permission('infra:file:query'));

    // infra/job、infra/job-log：JobController、JobLogController（两张表 @TenantIgnore，请求仍按普通接口校验租户；
    // trigger、sync 经 Channel 交给调度进程，见 JobService）
    $admin->post('/infra/job/create', [JobController::class, 'createJob'], Access::permission('infra:job:create'));
    $admin->put('/infra/job/update', [JobController::class, 'updateJob'], Access::permission('infra:job:update'));
    $admin->put('/infra/job/update-status', [JobController::class, 'updateJobStatus'], Access::permission('infra:job:update'));
    $admin->delete('/infra/job/delete', [JobController::class, 'deleteJob'], Access::permission('infra:job:delete'));
    $admin->delete('/infra/job/delete-list', [JobController::class, 'deleteJobList'], Access::permission('infra:job:delete'));
    $admin->put('/infra/job/trigger', [JobController::class, 'triggerJob'], Access::permission('infra:job:trigger'));
    $admin->post('/infra/job/sync', [JobController::class, 'syncJob'], Access::permission('infra:job:create'));
    $admin->get('/infra/job/get', [JobController::class, 'getJob'], Access::permission('infra:job:query'));
    $admin->get('/infra/job/page', [JobController::class, 'getJobPage'], Access::permission('infra:job:query'));
    $admin->get('/infra/job/get_next_times', [JobController::class, 'getJobNextTimes'], Access::permission('infra:job:query'));
    $admin->get('/infra/job/export-excel', [JobController::class, 'exportJobExcel'], Access::permission('infra:job:export'));
    $admin->get('/infra/job-log/get', [JobLogController::class, 'getJobLog'], Access::permission('infra:job:query'));
    $admin->get('/infra/job-log/page', [JobLogController::class, 'getJobLogPage'], Access::permission('infra:job:query'));
    // 任务日志导出在 Java 里同属 JobLogController，权限码是 infra:job:export（不是 infra:job-log:export）
    $admin->get('/infra/job-log/export-excel', [JobLogController::class, 'exportJobLogExcel'], Access::permission('infra:job:export'));

    // infra/api-access-log、infra/api-error-log：ApiAccessLogController、ApiErrorLogController
    $admin->get('/infra/api-access-log/get', [ApiAccessLogController::class, 'getApiAccessLog'], Access::permission('infra:api-access-log:query'));
    $admin->get('/infra/api-access-log/page', [ApiAccessLogController::class, 'getApiAccessLogPage'], Access::permission('infra:api-access-log:query'));
    $admin->get('/infra/api-access-log/export-excel', [ApiAccessLogController::class, 'exportApiAccessLogExcel'], Access::permission('infra:api-access-log:export'));
    $admin->put('/infra/api-error-log/update-status', [ApiErrorLogController::class, 'updateApiErrorLogProcess'], Access::permission('infra:api-error-log:update-status'));
    $admin->get('/infra/api-error-log/get', [ApiErrorLogController::class, 'getApiErrorLog'], Access::permission('infra:api-error-log:query'));
    $admin->get('/infra/api-error-log/page', [ApiErrorLogController::class, 'getApiErrorLogPage'], Access::permission('infra:api-error-log:query'));
    $admin->get('/infra/api-error-log/export-excel', [ApiErrorLogController::class, 'exportApiErrorLogExcel'], Access::permission('infra:api-error-log:export'));

    // infra/redis：RedisController
    $admin->get('/infra/redis/get-monitor-info', [RedisController::class, 'getRedisMonitorInfo'], Access::permission('infra:redis:get-monitor-info'));

    // infra/sse：SseController（get-config 只要求登录）。/infra/ws、/infra/sse/connect、/infra/sse/close 在 Workerman 网关
    $admin->get('/infra/sse/get-config', [SseController::class, 'getConfig'], Access::authenticated());
    $admin->post('/infra/sse/send-demo', [SseController::class, 'sendDemo'], Access::permission('infra:sse:send'));
};
