<?php

declare(strict_types=1);

namespace tests\Unit\framework\job;

use app\framework\config\YudaoConfig;
use app\framework\job\JobControlMessage;
use app\framework\job\JobDefinition;
use app\framework\job\JobExecution;
use app\framework\job\RootCauseMessage;
use PHPUnit\Framework\TestCase;

/**
 * 控制消息、执行描述、根因文本的编解码。
 */
final class JobMessagesTest extends TestCase
{
    private const string REQUEST_ID = '0123456789abcdef0123456789abcdef';

    public function testTriggerRequestRoundTrip(): void
    {
        $json = JobControlMessage::trigger(self::REQUEST_ID, 27, 'jobLogCleanJob', '参数 "x"');

        self::assertSame(
            ['requestId' => self::REQUEST_ID, 'type' => 'trigger', 'jobId' => 27, 'handlerName' => 'jobLogCleanJob', 'handlerParam' => '参数 "x"'],
            JobControlMessage::parseRequest($json),
        );
        self::assertSame(
            ['requestId' => self::REQUEST_ID, 'type' => 'trigger', 'jobId' => 27, 'handlerName' => 'a', 'handlerParam' => null],
            JobControlMessage::parseRequest(JobControlMessage::trigger(self::REQUEST_ID, 27, 'a', null)),
        );
    }

    public function testSyncRequest(): void
    {
        $parsed = JobControlMessage::parseRequest(JobControlMessage::sync(self::REQUEST_ID));

        self::assertNotNull($parsed);
        self::assertSame('sync', $parsed['type']);
        self::assertSame(self::REQUEST_ID, $parsed['requestId']);
    }

    public function testInvalidRequestsAreRejected(): void
    {
        foreach ([
            null, 5, '', 'not json', '[]', '{}', '"x"',
            '{"requestId":"short","type":"sync"}',
            '{"requestId":"0123456789ABCDEF0123456789abcdef","type":"sync"}',
            '{"requestId":"' . self::REQUEST_ID . '","type":"other"}',
            '{"requestId":"' . self::REQUEST_ID . '","type":"trigger"}',
            '{"requestId":"' . self::REQUEST_ID . '","type":"trigger","jobId":"7","handlerName":"a","handlerParam":null}',
            '{"requestId":"' . self::REQUEST_ID . '","type":"trigger","jobId":7,"handlerName":"a"}',
            '{"requestId":"' . self::REQUEST_ID . '","type":"trigger","jobId":7,"handlerName":"a","handlerParam":5}',
        ] as $data) {
            self::assertNull(JobControlMessage::parseRequest($data), var_export($data, true));
        }
    }

    public function testReplyRoundTripAndRequestIdCheck(): void
    {
        $json = JobControlMessage::reply(self::REQUEST_ID, false, '调度进程正在停止');

        self::assertSame(['ok' => false, 'message' => '调度进程正在停止'], JobControlMessage::parseReply($json, self::REQUEST_ID));
        self::assertNull(JobControlMessage::parseReply($json, str_repeat('a', 32)), '别的请求的回执不接受');
        self::assertNull(JobControlMessage::parseReply('{"requestId":"' . self::REQUEST_ID . '","ok":"yes","message":""}', self::REQUEST_ID));
        self::assertNull(JobControlMessage::parseReply(['ok' => true], self::REQUEST_ID));
    }

    public function testAckChannelIsPerRequest(): void
    {
        self::assertSame('yudao:job:ack:' . self::REQUEST_ID, JobControlMessage::ackChannel(self::REQUEST_ID));
        self::assertSame('yudao:job:control', JobControlMessage::CONTROL_CHANNEL);
    }

    public function testExecutionKinds(): void
    {
        $definition = new JobDefinition(8, 'aJob', null, '* * * * * ?', 3, 500);

        self::assertEquals(new JobExecution(8, 'aJob', null, 3, 500, false), JobExecution::cron($definition));
        self::assertEquals(new JobExecution(8, 'aJob', null, 0, 0, true), JobExecution::manual($definition), '手动触发不带重试');
    }

    public function testExecutionJsonRoundTrip(): void
    {
        $execution = new JobExecution(8, 'aJob', "多行\n参数 \"x\" é", 3, 500, false);

        self::assertEquals($execution, JobExecution::fromJson($execution->toJson()));
        self::assertSame('owner', JobExecution::fromJson($execution->toJson('owner'))->leaseToken);
        self::assertEquals(new JobExecution(8, 'aJob', null, 0, 0, true), JobExecution::fromJson((new JobExecution(8, 'aJob', null, 0, 0, true))->toJson()));
    }

    public function testExecutionJsonRejectsMalformed(): void
    {
        foreach (['', 'x', '[]', '{"jobId":1}', '{"jobId":"1","handlerName":"a","handlerParam":null,"retryCount":0,"retryInterval":0,"manual":false}',
            '{"jobId":1,"handlerName":"a","handlerParam":null,"retryCount":0,"retryInterval":0}'] as $json) {
            try {
                JobExecution::fromJson($json);
                self::fail('应当拒绝：' . $json);
            } catch (\InvalidArgumentException) {
                $this->addToAssertionCount(1);
            }
        }
    }

    public function testDefinitionSignatureCoversSchedulingColumnsOnly(): void
    {
        $base = new JobDefinition(1, 'aJob', 'p', '0 0 3 * * ?', 1, 10);

        self::assertSame($base->signature(), (new JobDefinition(1, 'aJob', 'p', '0 0 3 * * ?', 1, 10, true, new \DateTimeImmutable()))->signature());
        foreach ([
            new JobDefinition(1, 'bJob', 'p', '0 0 3 * * ?', 1, 10),
            new JobDefinition(1, 'aJob', null, '0 0 3 * * ?', 1, 10),
            new JobDefinition(1, 'aJob', 'p', '0 0 4 * * ?', 1, 10),
            new JobDefinition(1, 'aJob', 'p', '0 0 3 * * ?', 2, 10),
            new JobDefinition(1, 'aJob', 'p', '0 0 3 * * ?', 1, 11),
            new JobDefinition(1, 'aJob', 'p', '0 0 3 * * ?', 1, 10, false),
        ] as $changed) {
            self::assertNotSame($base->signature(), $changed->signature());
        }
    }

    public function testRootCauseMessageFormat(): void
    {
        self::assertSame('RuntimeException: x', RootCauseMessage::of(new \RuntimeException('x')));
        self::assertSame('DomainException: root', RootCauseMessage::of(new \RuntimeException('outer', 0, new \LogicException('mid', 0, new \DomainException('root')))));
        self::assertSame('ServiceException: [1] m', RootCauseMessage::of(new \app\framework\common\exception\ServiceException(1, 'm')));
        self::assertSame('RuntimeException: ', RootCauseMessage::of(new \RuntimeException()), '空消息写成空串（Java 的 null 消息写成 null）');
    }

    public function testSchedulerConfig(): void
    {
        $base = ['YUDAO_DATABASE_URL' => 'mysql://u:p@h:3306/d', 'YUDAO_REDIS_URL' => 'redis://:p@h:6379/0'];

        self::assertFalse(YudaoConfig::fromEnv($base)->jobClusterEnable);
        self::assertTrue(YudaoConfig::fromEnv($base + ['YUDAO_JOB_CLUSTER_ENABLE' => 'true'])->jobClusterEnable);
        self::assertSame(1000, YudaoConfig::fromEnv($base)->jobReconcileIntervalMillis, '默认 1 秒');
        self::assertSame(250, YudaoConfig::fromEnv($base + ['YUDAO_JOB_RECONCILE_INTERVAL' => '250ms'])->jobReconcileIntervalMillis);
        self::assertSame(2000, YudaoConfig::fromEnv($base + ['YUDAO_JOB_RECONCILE_INTERVAL' => '2s'])->jobReconcileIntervalMillis);
        $this->expectException(\RuntimeException::class);
        YudaoConfig::fromEnv($base + ['YUDAO_JOB_RECONCILE_INTERVAL' => '0']);
    }
}
