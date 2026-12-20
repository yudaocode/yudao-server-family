<?php

declare(strict_types=1);

namespace tests\Unit\framework\job;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\job\JobControlClient;
use PHPUnit\Framework\TestCase;
use Psr\Log\NullLogger;

/**
 * FPM 侧的控制命令：对本机假 Channel 服务端（tests/fixtures/framework/job/fake_channel.php，单独的进程）发 trigger、sync，
 * 只有收到本次请求的成功回执才返回；其余都是 code 500 的系统异常：连不上是「没有发出」，发出后没有回执或连接断开是「结果未知」
 * （调度进程可能已经收到），被拒绝用调度进程给的文案。
 */
final class JobControlClientTest extends TestCase
{
    private static string $dir;

    /** @var list<resource> */
    private array $processes = [];

    public static function setUpBeforeClass(): void
    {
        self::$dir = sys_get_temp_dir() . '/yudao-job-control-' . bin2hex(random_bytes(4));
        mkdir(self::$dir, 0700);
    }

    public static function tearDownAfterClass(): void
    {
        foreach (glob(self::$dir . '/*') ?: [] as $file) {
            @unlink($file);
        }
        @rmdir(self::$dir);
    }

    protected function tearDown(): void
    {
        foreach ($this->processes as $process) {
            proc_terminate($process, SIGKILL);
            proc_close($process);
        }
        $this->processes = [];
    }

    /**
     * @param array<string, mixed> $config
     * @return array{0: int, 1: string} 端口与请求日志文件
     */
    private function startChannel(array $config): array
    {
        $id = bin2hex(random_bytes(4));
        $portFile = self::$dir . '/' . $id . '.port';
        $logFile = self::$dir . '/' . $id . '.log';
        $configFile = self::$dir . '/' . $id . '.json';
        file_put_contents($configFile, json_encode(['portFile' => $portFile, 'logFile' => $logFile] + $config, JSON_THROW_ON_ERROR));
        $script = __DIR__ . '/../../../fixtures/framework/job/fake_channel.php';
        $process = proc_open([PHP_BINARY, $script, $configFile], [0 => ['file', '/dev/null', 'r'], 1 => ['file', '/dev/null', 'w'], 2 => ['file', '/dev/null', 'w']], $pipes);
        self::assertIsResource($process);
        $this->processes[] = $process;
        for ($i = 0; $i < 200 && !is_file($portFile); ++$i) {
            usleep(20_000);
        }
        self::assertFileExists($portFile, '假 Channel 没有启动');

        return [(int) file_get_contents($portFile), $logFile];
    }

    private function client(int $port, float $timeout = 2.0): JobControlClient
    {
        $config = YudaoConfig::fromEnv([
            'YUDAO_DATABASE_URL' => 'mysql://u:p@h:3306/d',
            'YUDAO_REDIS_URL' => 'redis://:p@h:6379/0',
            'YUDAO_CHANNEL_HOST' => '127.0.0.1',
            'YUDAO_CHANNEL_PORT' => (string) $port,
        ]);

        return new JobControlClient($config, new NullLogger(), $timeout);
    }

    private function failure(\Closure $call): ServiceException
    {
        try {
            $call();
        } catch (ServiceException $e) {
            return $e;
        }
        self::fail('应当抛出 ServiceException');
    }

    public function testTriggerReturnsOnAckAndSendsTheJob(): void
    {
        [$port, $logFile] = $this->startChannel(['mode' => 'ack']);

        $this->client($port)->trigger(27, 'jobLogCleanJob', '参数');

        /** @var list<array<string, mixed>> $requests */
        $requests = json_decode((string) file_get_contents($logFile), true, 512, JSON_THROW_ON_ERROR);
        self::assertCount(1, $requests);
        self::assertSame(['trigger', 27, 'jobLogCleanJob', '参数'], [$requests[0]['type'], $requests[0]['jobId'], $requests[0]['handlerName'], $requests[0]['handlerParam']]);
    }

    public function testSyncReturnsOnAck(): void
    {
        [$port, $logFile] = $this->startChannel(['mode' => 'ack']);

        $this->client($port)->sync();

        /** @var list<array<string, mixed>> $requests */
        $requests = json_decode((string) file_get_contents($logFile), true, 512, JSON_THROW_ON_ERROR);
        self::assertSame('sync', $requests[0]['type']);
    }

    public function testRepliesForOtherRequestsAreIgnored(): void
    {
        [$port] = $this->startChannel(['mode' => 'foreign']);

        $this->client($port)->sync();

        $this->addToAssertionCount(1);
    }

    public function testSlowAckWithinTheDeadlineSucceeds(): void
    {
        [$port] = $this->startChannel(['mode' => 'slow', 'delayMs' => 400]);

        $this->client($port, 3.0)->sync();

        $this->addToAssertionCount(1);
    }

    public function testNoAckAfterPublishIsUnknown(): void
    {
        [$port, $logFile] = $this->startChannel(['mode' => 'silent']);
        $start = microtime(true);

        $error = $this->failure(fn() => $this->client($port, 0.6)->trigger(1, 'aJob', null));

        self::assertSame(500, $error->errorCode);
        self::assertSame(JobControlClient::TRIGGER_UNKNOWN_MESSAGE, $error->errorMsg);
        self::assertCount(1, json_decode((string) file_get_contents($logFile), true, 512, JSON_THROW_ON_ERROR), '命令已到达服务端');
        self::assertGreaterThanOrEqual(0.5, microtime(true) - $start);
        self::assertLessThan(2.0, microtime(true) - $start);
    }

    public function testConnectionClosedAfterPublishIsUnknown(): void
    {
        [$port, $logFile] = $this->startChannel(['mode' => 'close']);

        $error = $this->failure(fn() => $this->client($port)->sync());

        self::assertSame(500, $error->errorCode);
        self::assertSame(JobControlClient::SYNC_UNKNOWN_MESSAGE, $error->errorMsg);
        self::assertCount(1, json_decode((string) file_get_contents($logFile), true, 512, JSON_THROW_ON_ERROR), '命令已到达服务端');

        $error = $this->failure(fn() => $this->client($port)->trigger(1, 'aJob', null));
        self::assertSame(JobControlClient::TRIGGER_UNKNOWN_MESSAGE, $error->errorMsg);
    }

    public function testRejectedByScheduler(): void
    {
        [$port] = $this->startChannel(['mode' => 'reject']);

        $error = $this->failure(fn() => $this->client($port)->sync());

        self::assertSame(500, $error->errorCode);
        self::assertSame('定时任务调度进程正在停止', $error->errorMsg);
    }

    public function testChannelUnavailable(): void
    {
        $socket = stream_socket_server('tcp://127.0.0.1:0');
        self::assertIsResource($socket);
        $name = (string) stream_socket_get_name($socket, false);
        fclose($socket);
        $port = (int) substr($name, (int) strrpos($name, ':') + 1);

        $error = $this->failure(fn() => $this->client($port)->trigger(1, 'aJob', null));

        self::assertSame(500, $error->errorCode);
        self::assertSame(JobControlClient::NOT_SENT_MESSAGE, $error->errorMsg);
    }
}
