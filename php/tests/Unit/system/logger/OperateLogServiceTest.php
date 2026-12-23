<?php

declare(strict_types=1);

namespace tests\Unit\system\logger;

use app\framework\config\YudaoConfig;
use app\framework\db\enums\DbType;
use app\framework\operatelog\OperateLogRecord;
use app\framework\operatelog\OperateLogRequest;
use app\system\logger\OperateLogService;
use PHPUnit\Framework\TestCase;
use think\db\BaseQuery;
use think\db\PDOConnection;
use think\db\Query;

final class OperateLogServiceTest extends TestCase
{
    /**
     * Java 9be291b8 实跑：creator、updater 为操作人；User-Agent 超过列宽时这条日志写库失败，不截断。
     */
    public function testWritesOperatorAndOriginalValues(): void
    {
        $rows = [];
        $conn = $this->createStub(PDOConnection::class);
        $conn->method('getConfig')->willReturnCallback(static fn(string $name = ''): string => $name === 'type' ? DbType::MY_SQL : '');
        $conn->method('newQuery')->willReturnCallback(static fn() => (new Query($conn))->setOption('filter', []));
        $conn->method('insert')->willReturnCallback(static function (BaseQuery $query) use (&$rows): int {
            $rows[] = $query->getOption('data');

            return 1;
        });
        $config = YudaoConfig::fromEnv(['YUDAO_DATABASE_URL' => 'mysql://test:test@localhost/test', 'YUDAO_REDIS_URL' => 'redis://localhost/0']);
        $url = '/admin-api/' . str_repeat('u', 300);
        $agent = str_repeat('a', 600);

        (new OperateLogService($conn, $config))->createOperateLogs(
            1,
            new OperateLogRequest(7, 2, 'POST', $url, '127.0.0.1', $agent),
            [new OperateLogRecord('SYSTEM 角色', '创建角色', 9, str_repeat('中', 2001))],
        );

        self::assertCount(1, $rows);
        self::assertSame(['7', '7'], [$rows[0]['creator'], $rows[0]['updater']]);
        self::assertSame([$url, $agent, str_repeat('中', 2001)], [$rows[0]['request_url'], $rows[0]['user_agent'], $rows[0]['action']]);
    }
}
