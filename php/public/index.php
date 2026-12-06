<?php

declare(strict_types=1);

// PHP-FPM 入口：ThinkPHP 8.1 处理 /admin-api 的 HTTP 请求。代码目录只读，运行时目录放在系统临时目录。

namespace think;

require __DIR__ . '/../vendor/autoload.php';

$app = new App(dirname(__DIR__) . DIRECTORY_SEPARATOR);
$app->setRuntimePath(sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'yudao-think-runtime' . DIRECTORY_SEPARATOR);
$http = $app->http;
$response = $http->run();
$response->send();
$http->end($response);
