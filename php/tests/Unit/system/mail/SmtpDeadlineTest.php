<?php

declare(strict_types=1);

namespace tests\Unit\system\mail;

use app\system\mail\MailSendService;
use app\system\mail\smtp\SmtpAccount;
use app\system\mail\smtp\SmtpClock;
use app\system\mail\smtp\SmtpConnection;
use app\system\mail\smtp\SmtpEnvelope;
use app\system\mail\smtp\SmtpFailure;
use app\system\mail\smtp\SmtpOptions;
use app\system\mail\smtp\SmtpSender;
use app\system\mail\smtp\SmtpSendException;
use PHPUnit\Framework\TestCase;

/**
 * SMTP 的绝对截止与投递结果（受控时钟 + 进程内受控流，不访问网络、不 sleep）：每次读写前按步骤截止与整封截止中较早的
 * 一个重新计算剩余时间；到时不再发起 I/O；QUIT 受两者约束且超时仍算成功；认证被拒后收尾越过截止仍报认证失败；账号
 * timeout 超过 10 分钟时整封上限仍为 10 分钟；预期之外的异常只写受控原因；STARTTLS 的 220 之后有多余明文时终止。
 */
final class SmtpDeadlineTest extends TestCase
{
    private static function envelope(): SmtpEnvelope
    {
        return new SmtpEnvelope('', 'from@example.com', ['a@example.com'], [], [], 'subject', '<p>hi</p>', new \DateTimeImmutable('2026-12-06 10:00:00', new \DateTimeZone('UTC')));
    }

    private static function deliver(ScriptedSmtpServer $server, int $timeoutMillis, bool $startTls = false): string
    {
        return SmtpSender::deliver(
            new SmtpOptions(localName: 'test'),
            new SmtpAccount('127.0.0.1', 25, 'u', 'p', false, $startTls, $timeoutMillis),
            self::envelope(),
            $server->clock,
            static fn(float $step, float $deadline, SmtpClock $clock): SmtpConnection => SmtpConnection::wrap(ScriptedSmtpStream::open($server), $clock, $step, $deadline),
        );
    }

    private static function failure(\Closure $call): string
    {
        try {
            $call();
        } catch (SmtpSendException $e) {
            return $e->getMessage();
        }
        self::fail('应发送失败');
    }

    private static function connection(ScriptedSmtpServer $server, float $step, float $deadline): SmtpConnection
    {
        return SmtpConnection::wrap(ScriptedSmtpStream::open($server), $server->clock, $step, $deadline);
    }

    private static function assertTimeout(\Closure $call): void
    {
        try {
            $call();
        } catch (SmtpFailure $e) {
            self::assertTrue($e->timeout, $e->reason);

            return;
        }
        self::fail('应超时');
    }

    public function testNormalDeliveryArmsEveryIo(): void
    {
        $server = new ScriptedSmtpServer();
        self::assertMatchesRegularExpression('/^<[0-9a-f]{32}@test>$/', self::deliver($server, 10_000));
        self::assertSame(['EHLO test', 'AUTH PLAIN AHUAcA==', 'MAIL FROM:<from@example.com>', 'RCPT TO:<a@example.com>', 'DATA', 'QUIT'], $server->commands);
        // 每次读写都设了时限：步骤 10 秒；QUIT 取 5 秒
        self::assertGreaterThanOrEqual($server->reads + $server->writes, count($server->timeouts));
        self::assertEqualsWithDelta(5.0, $server->timeouts[count($server->timeouts) - 1], 1e-6);
        foreach (array_slice($server->timeouts, 0, -2) as $timeout) {
            self::assertEqualsWithDelta(10.0, $timeout, 1e-6);
        }
    }

    public function testExactRemainingThenExpiredDoesNoIo(): void
    {
        $server = new ScriptedSmtpServer();
        $conn = self::connection($server, 10.0, 0.25);
        self::assertSame([220, 'fake ESMTP'], $conn->readResponse(220));
        self::assertEqualsWithDelta(0.25, $server->timeouts[0], 1e-6);
        // 恰好到整封截止：不再写命令
        $server->clock->now = 0.25;
        $writes = $server->writes;
        self::assertTimeout(static fn() => $conn->cmd(250, 'NOOP'));
        self::assertSame([$writes, []], [$server->writes, $server->commands]);
        // 步骤截止先到时同样不再 I/O
        $server = new ScriptedSmtpServer(greet: false);
        $conn = self::connection($server, 1.0, 100.0);
        $server->clock->now = 1.0;
        self::assertTimeout(static fn() => $conn->readResponse(220));
        self::assertSame(0, $server->reads);
    }

    public function testMultilineReplyStopsAtStepDeadline(): void
    {
        $server = new ScriptedSmtpServer(greet: false);
        foreach (['250-a', '250-b', '250-c', '250 d'] as $line) {
            $server->queue($line . "\r\n", 0.4);
        }
        $conn = self::connection($server, 1.0, 100.0);
        self::assertTimeout(static fn() => $conn->readResponse(250));
        // 每读一段都按剩余时间重设：1.0、0.6、0.2，第四段之前已过步骤截止，不再读
        self::assertSame(3, $server->reads);
        self::assertCount(3, $server->timeouts);
        foreach ([1.0, 0.6, 0.2] as $i => $want) {
            self::assertEqualsWithDelta($want, $server->timeouts[$i], 2e-6);
        }
    }

    public function testPartialWritesStopAtStepDeadline(): void
    {
        $server = new ScriptedSmtpServer(greet: false, writeChunk: 1000, writeCost: 0.3);
        $conn = self::connection($server, 1.0, 100.0);
        self::assertTimeout(static fn() => $conn->write(str_repeat('x', 10_000)));
        self::assertSame([4, 4000], [$server->writes, $server->accepted]);
        foreach ([1.0, 0.7, 0.4, 0.1] as $i => $want) {
            self::assertEqualsWithDelta($want, $server->timeouts[$i], 2e-6);
        }
        // 下一步重新起算步骤截止
        $server->queue("250 ok\r\n");
        $conn->beginStep();
        self::assertSame([250, 'ok'], $conn->readResponse(250));
        self::assertEqualsWithDelta(1.0, $server->timeouts[count($server->timeouts) - 1], 1e-6);
    }

    public function testQuitBoundedByQuitLimitAndTotalDeadline(): void
    {
        // QUIT 不应答：按 5 秒等待后放弃，仍算成功
        $server = new ScriptedSmtpServer(stall: 'QUIT');
        self::deliver($server, 10_000);
        self::assertEqualsWithDelta(5.0, $server->timeouts[count($server->timeouts) - 1], 1e-6);
        // DATA 被接收时整封只剩 0.3 秒：QUIT 只等 0.3 秒
        $server = new ScriptedSmtpServer(cost: ['.' => 599.7], stall: 'QUIT');
        self::deliver($server, 10_000);
        self::assertEqualsWithDelta(0.3, $server->timeouts[count($server->timeouts) - 1], 1e-6);
        self::assertContains('QUIT', $server->commands);
        // DATA 被接收时已过整封截止：不再发 QUIT，仍算成功
        $server = new ScriptedSmtpServer(cost: ['.' => 600.5]);
        self::deliver($server, 10_000);
        self::assertNotContains('QUIT', $server->commands);
    }

    public function testAuthRejectionKeptWhenCleanupCrossesDeadline(): void
    {
        // 读到 535 时已过整封截止：取消认证的 `*` 与 QUIT 不再发送，报告的仍是认证被拒
        $server = new ScriptedSmtpServer(reject: ['AUTH' => '535 bad credentials'], cost: ['AUTH' => 700.0]);
        self::assertSame('SMTP 认证失败：服务器永久拒绝，应答码 535', self::failure(static fn() => self::deliver($server, 10_000)));
        self::assertSame(['EHLO test', 'AUTH PLAIN AHUAcA=='], $server->commands);
        // 截止之内照常取消认证并 QUIT
        $server = new ScriptedSmtpServer(reject: ['AUTH' => '535 bad credentials']);
        self::assertSame('SMTP 认证失败：服务器永久拒绝，应答码 535', self::failure(static fn() => self::deliver($server, 10_000)));
        self::assertSame(['EHLO test', 'AUTH PLAIN AHUAcA==', '*', 'QUIT'], $server->commands);
    }

    public function testStepAndTotalTimeoutMessages(): void
    {
        $server = new ScriptedSmtpServer(stall: 'MAIL');
        self::assertSame('SMTP 投递超时（2000 毫秒）', self::failure(static fn() => self::deliver($server, 2000)));
        // 库里超过 10 分钟的历史 timeout：步骤时限被整封剩余时间截断，整封上限仍为 10 分钟
        $server = new ScriptedSmtpServer(stall: 'MAIL');
        self::assertSame('SMTP 投递超时（整体超过 600000 毫秒）', self::failure(static fn() => self::deliver($server, 900_000)));
        self::assertEqualsWithDelta(600.0, $server->timeouts[count($server->timeouts) - 1], 1e-6);
        // timeout 为 0 时单步 60 秒
        $server = new ScriptedSmtpServer(stall: 'EHLO');
        self::assertSame('SMTP 连接超时（60000 毫秒）', self::failure(static fn() => self::deliver($server, 0)));
    }

    public function testUnexpectedErrorIsControlled(): void
    {
        try {
            SmtpSender::deliver(new SmtpOptions(localName: 'test'), new SmtpAccount('h', 25, 'u', 'p', false, false, 1000), self::envelope(), new ControlledClock(), static function (): SmtpConnection {
                throw new \RuntimeException('secret-host-detail');
            });
            self::fail('应发送失败');
        } catch (SmtpSendException $e) {
            self::assertSame('SMTP 连接失败：内部错误', $e->getMessage());
            self::assertInstanceOf(\RuntimeException::class, $e->getPrevious());
        }
    }

    public function testStartTlsRejectsBufferedPlaintext(): void
    {
        $server = new ScriptedSmtpServer(ehlo: ['STARTTLS', 'AUTH PLAIN'], extra: ['STARTTLS' => "250 injected\r\n"]);
        self::assertSame('SMTP STARTTLS 失败：服务器应答无法解析', self::failure(static fn() => self::deliver($server, 10_000, true)));
        self::assertSame(['EHLO test', 'STARTTLS'], $server->commands);
        // 对照：220 之后没有多余字节时进入握手（受控流不支持 TLS，握手失败）
        $server = new ScriptedSmtpServer(ehlo: ['STARTTLS', 'AUTH PLAIN']);
        self::assertSame('SMTP STARTTLS 失败：TLS 握手失败', self::failure(static fn() => self::deliver($server, 10_000, true)));
    }

    public function testExtensionNamesIgnoreCase(): void
    {
        // Angus Mail 以大写作键：服务端写成小写的 starttls 同样进入 STARTTLS（受控流不支持 TLS，握手失败），不会跳过加密
        $server = new ScriptedSmtpServer(ehlo: ['starttls', 'Auth PLAIN']);
        self::assertSame('SMTP STARTTLS 失败：TLS 握手失败', self::failure(static fn() => self::deliver($server, 10_000, true)));
        self::assertSame(['EHLO test', 'STARTTLS'], $server->commands);
    }

    public function testReplySizeLimits(): void
    {
        // 多行应答超过 1000 行：不再读后续的行，按应答无法解析
        $server = new ScriptedSmtpServer(greet: false);
        $server->queue(str_repeat("220-fake\r\n", 1000) . "220 fake\r\n");
        self::assertSame('SMTP 连接失败：服务器应答无法解析', self::failure(static fn() => self::deliver($server, 10_000)));
        // 单行超过 1 MiB、换行落在后一块里：同样拒绝（原先只在没有换行时检查长度）
        $server = new ScriptedSmtpServer(greet: false);
        $server->queue('220 ' . str_repeat('a', (1 << 20) - 10) . 'bbbbbbbbbbbbbbbbbbbb' . "\r\n");
        self::assertSame('SMTP 连接失败：服务器应答无法解析', self::failure(static fn() => self::deliver($server, 10_000)));
        // 每行都不到单行上限、累计超过 1 MiB（三行各 400 KiB）：同样拒绝；累计恰好 1 MiB 照常
        $server = new ScriptedSmtpServer(greet: false);
        $server->queue(str_repeat('220-' . str_repeat('a', 400 * 1024) . "\r\n", 2) . '220 ' . str_repeat('a', 400 * 1024) . "\r\n");
        self::assertSame('SMTP 连接失败：服务器应答无法解析', self::failure(static fn() => self::deliver($server, 10_000)));
        $server = new ScriptedSmtpServer(greet: false);
        $line = '220-' . str_repeat('a', 512 * 1024 - 7) . "\r\n";
        $server->queue($line . '220 ' . str_repeat('a', 512 * 1024 - 7) . "\r\n");
        self::deliver($server, 10_000);
        self::assertSame('EHLO test', $server->commands[0]);
        // 恰好 1000 行照常
        $server = new ScriptedSmtpServer(greet: false);
        $server->queue(str_repeat("220-fake\r\n", 999) . "220 fake\r\n");
        self::deliver($server, 10_000);
        self::assertSame('EHLO test', $server->commands[0]);
    }

    public function testDeliveryResult(): void
    {
        self::assertSame([['send_status' => MailSendService::SEND_STATUS_SUCCESS, 'send_message_id' => '<id@test>'], null], MailSendService::deliveryResult(static fn(): string => '<id@test>'));
        $smtp = new SmtpSendException('SMTP 投递失败：服务器永久拒绝，应答码 550');
        self::assertSame(
            [['send_status' => MailSendService::SEND_STATUS_FAILURE, 'send_exception' => 'SMTP 投递失败：服务器永久拒绝，应答码 550'], $smtp],
            MailSendService::deliveryResult(static fn(): string => throw $smtp),
        );
        // 预期之外的异常：受控原因，不写异常原文
        $error = new \TypeError('password=secret');
        [$values, $cause] = MailSendService::deliveryResult(static fn(): string => throw $error);
        self::assertSame(['send_status' => MailSendService::SEND_STATUS_FAILURE, 'send_exception' => '邮件发送失败：内部错误'], $values);
        self::assertSame($error, $cause);
    }
}
