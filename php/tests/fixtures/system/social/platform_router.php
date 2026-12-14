<?php

declare(strict_types=1);

// CurlSocialHttpTest 用的假平台（php -S 的路由脚本）。
$path = (string) parse_url((string) ($_SERVER['REQUEST_URI'] ?? '/'), PHP_URL_PATH);
switch ($path) {
    case '/redirect':
        header('Location: /elsewhere', true, 302);
        echo 'moved';
        break;
    case '/elsewhere':
        echo '{"followed":true}';
        break;
    case '/big':
        $chunk = str_repeat('a', 1 << 20);
        for ($i = 0; $i < 9; ++$i) {
            echo $chunk;
        }
        break;
    case '/slow':
        sleep(3);
        echo '{}';
        break;
    default:
        http_response_code(400);
        header('Content-Type: application/json');
        echo json_encode([
            'method' => $_SERVER['REQUEST_METHOD'] ?? '',
            'uri' => $_SERVER['REQUEST_URI'] ?? '',
            'host' => $_SERVER['HTTP_HOST'] ?? '',
            'type' => $_SERVER['CONTENT_TYPE'] ?? '',
            'token' => $_SERVER['HTTP_X_ACS_DINGTALK_ACCESS_TOKEN'] ?? null,
            'expect' => $_SERVER['HTTP_EXPECT'] ?? null,
            'body' => file_get_contents('php://input'),
        ]);
}
