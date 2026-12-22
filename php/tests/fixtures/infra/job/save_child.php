<?php

declare(strict_types=1);

/*
 * JobServiceTest 的子进程：用独立的数据库连接保存一次定时任务，先输出一行 ready，再输出一行 JSON：成功 {"id": 任务编号}，业务失败
 * {"code": 错误码}，其它失败 {"error": 异常类名, "message": 异常消息}。连接配置同集成测试。
 *
 * 用法：php save_child.php <任务编号，0 为创建> <处理器名> <任务名> <开始时刻，Unix 秒，可带小数>
 */

use app\framework\common\exception\ServiceException;
use app\infra\job\JobSaveReqVO;
use app\infra\job\JobService;
use tests\Integration\IntegrationTestCase;
use think\db\PDOConnection;

require dirname(__DIR__, 4) . '/vendor/autoload.php';

[, $id, $handler, $name, $startAt] = $argv + [null, '0', '', '', '0'];
$probe = new class ('child') extends IntegrationTestCase {
    public static function service(): JobService
    {
        $conn = self::conn();
        assert($conn instanceof PDOConnection);
        $conn->query('SELECT 1');

        return self::make(JobService::class);
    }
};
$service = $probe::service();
echo "ready\n";
usleep(max(0, (int) (((float) $startAt - microtime(true)) * 1_000_000)));
try {
    $req = new JobSaveReqVO($id === '0' ? null : (int) $id, (string) $name, (string) $handler, 'p', '0 0 3 * * ?', 0, 0, null);
    if ($id === '0') {
        $result = ['id' => $service->createJob(7, $req)];
    } else {
        $service->updateJob(7, $req);
        $result = ['id' => (int) $id];
    }
} catch (ServiceException $e) {
    $result = ['code' => $e->errorCode];
} catch (Throwable $e) {
    $result = ['error' => $e::class, 'message' => $e->getMessage()];
}
echo json_encode($result, JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR), "\n";
