<?php

declare(strict_types=1);

namespace tests\Unit\framework\job;

use app\framework\job\JobExecution;
use app\framework\job\JobProcessSupervisor;
use PHPUnit\Framework\TestCase;
use Psr\Log\NullLogger;

/** 失锁后的终止：响应 SIGTERM 的进程自己退出，不响应的超过宽限后 SIGKILL。 */
final class JobProcessSupervisorTest extends TestCase
{
    public function testTerminateEscalatesToKill(): void
    {
        $ready = tempnam(sys_get_temp_dir(), 'job-supervisor-');
        self::assertIsString($ready);
        foreach (['SIG_IGN' => [0.5, 5.0], 'SIG_DFL' => [0.0, 0.5]] as $action => [$min, $max]) {
            file_put_contents($ready, '');
            $code = "pcntl_signal(SIGTERM, $action); stream_get_contents(STDIN); file_put_contents('$ready', 'x'); while (true) { sleep(60); }";
            $supervisor = new JobProcessSupervisor([PHP_BINARY, '-r', $code], sys_get_temp_dir(), new NullLogger());
            self::assertTrue($supervisor->start(new JobExecution(1, 'aJob', null, 0, 0, true)));
            try {
                $deadline = microtime(true) + 30;
                while (file_get_contents($ready) !== 'x') {
                    self::assertLessThan($deadline, microtime(true), '子进程没有就绪');
                    usleep(10_000);
                }
                $begin = microtime(true);
                $supervisor->terminate('aJob', 0.5);
                while (($finished = $supervisor->poll()) === [] && microtime(true) < $begin + 30) {
                    usleep(10_000);
                }
                self::assertSame(['aJob'], $finished);
                self::assertGreaterThanOrEqual($min, microtime(true) - $begin, $action);
                if ($action === 'SIG_IGN') {
                    self::assertLessThan($max, microtime(true) - $begin, $action);
                }
            } finally {
                $supervisor->signalAll(SIGKILL);
            }
        }
        unlink($ready);
    }
}
