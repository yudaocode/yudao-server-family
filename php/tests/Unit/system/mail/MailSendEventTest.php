<?php

declare(strict_types=1);

namespace tests\Unit\system\mail;

use app\framework\config\YudaoConfig;
use app\framework\web\AfterResponse;
use app\system\mail\MailSendMessage;
use PHPUnit\Framework\TestCase;
use Psr\Log\AbstractLogger;
use Psr\Log\LoggerInterface;
use think\App;
use think\db\Connection;
use think\db\ConnectionInterface;
use think\event\HttpEnd;

final class MailSendEventTest extends TestCase
{
    public function testDeliveryWaitsForHttpEndAndLogsOnlyFailureType(): void
    {
        $logger = new class extends AbstractLogger {
            /** @var list<array<mixed>> */
            public array $records = [];

            public function log($level, \Stringable|string $message, array $context = []): void
            {
                $this->records[] = $context;
            }
        };
        $app = new App();
        $app->loadEvent(require __DIR__ . '/../../../../app/event.php');
        $app->instance(LoggerInterface::class, $logger);
        $app->instance(YudaoConfig::class, YudaoConfig::fromEnv([
            'YUDAO_DATABASE_URL' => 'mysql://test:test@localhost/test',
            'YUDAO_REDIS_URL' => 'redis://localhost/0',
        ]));
        $connection = $this->createMock(Connection::class);
        $connection->expects(self::once())->method('newQuery')->willThrowException(new \RuntimeException('敏感内容'));
        $app->instance(ConnectionInterface::class, $connection);

        $app->event->trigger(new MailSendMessage(7, 21, 42, null, '标题', '正文', ['to@example.com'], [], ['bcc@example.com']));
        self::assertSame(1, $app->make(AfterResponse::class)->pending());
        self::assertSame([], $logger->records);

        $app->event->trigger(HttpEnd::class);
        $app->event->trigger(HttpEnd::class);
        self::assertSame([['logId' => 21, 'exception' => \RuntimeException::class]], $logger->records);
    }
}
