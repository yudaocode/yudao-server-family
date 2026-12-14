<?php

declare(strict_types=1);

/*
 * FileServiceTest 的子进程：用独立的数据库连接执行一次 FileService::createFile（操作人 7），输出 JSON：成功
 * {"url": ...}，失败 {"error": 异常类名}。连接配置同集成测试（YUDAO_TEST_DATABASE_URL、YUDAO_TEST_REDIS_URL）。
 *
 * 用法：php upload_child.php <directory> <name> <content>
 */

use app\infra\file\FileService;
use tests\Integration\IntegrationTestCase;

require dirname(__DIR__, 4) . '/vendor/autoload.php';

[, $directory, $name, $content] = $argv + [null, '', '', ''];
$probe = new class ('child') extends IntegrationTestCase {
    public static function service(): FileService
    {
        return self::make(FileService::class);
    }
};
try {
    $result = ['url' => $probe::service()->createFile(7, (string) $name, (string) $content, (string) $directory)];
} catch (Throwable $e) {
    $result = ['error' => $e::class];
}
echo json_encode($result, JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR), "\n";
