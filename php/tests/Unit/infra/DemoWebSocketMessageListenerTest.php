<?php

declare(strict_types=1);

namespace tests\Unit\infra;

use app\framework\common\enums\UserType;
use app\framework\common\exception\ServiceException;
use app\framework\security\LoginUser;
use app\framework\websocket\WebSocketMessageSender;
use app\infra\websocket\DemoWebSocketMessageListener;
use PHPUnit\Framework\TestCase;

final class DemoWebSocketMessageListenerTest extends TestCase
{
    /** @var list<array{?int, int, ?int, string, mixed}> */
    private array $sent = [];

    private function sender(): WebSocketMessageSender
    {
        return new class ($this->sent) implements WebSocketMessageSender {
            /**
             * @param list<array{?int, int, ?int, string, mixed}> $sent
             */
            public function __construct(private array &$sent) {}

            public function sendObject(?int $tenantId, int $userType, ?int $userId, string $type, mixed $content): void
            {
                $this->sent[] = [$tenantId, $userType, $userId, $type, $content];
            }
        };
    }

    private static function user(): LoginUser
    {
        return new LoginUser(7, UserType::ADMIN, 9, [], new \DateTimeImmutable('+1 hour'), []);
    }

    public function testSingleAndBroadcast(): void
    {
        $listener = new DemoWebSocketMessageListener();
        $listener->onMessage(self::user(), '{"text":"单发","toUserId":"8"}', $this->sender());
        $listener->onMessage(self::user(), '{"text":"群发","toUserId":""}', $this->sender());
        $listener->onMessage(self::user(), '{"text":"群发"}', $this->sender());

        self::assertSame([
            [9, 2, 8, 'demo-message-receive', ['fromUserId' => 7, 'text' => '单发', 'single' => true]],
            [9, 2, null, 'demo-message-receive', ['fromUserId' => 7, 'text' => '群发', 'single' => false]],
            [9, 2, null, 'demo-message-receive', ['fromUserId' => 7, 'text' => '群发', 'single' => false]],
        ], $this->sent);
    }

    public function testInvalidContentThrows(): void
    {
        $listener = new DemoWebSocketMessageListener();
        foreach ([null, 'null', '[1]', '{', '{"toUserId":"x"}'] as $content) {
            try {
                $listener->onMessage(self::user(), $content, $this->sender());
                self::fail('应该抛出异常：' . var_export($content, true));
            } catch (\InvalidArgumentException|\JsonException|ServiceException) {
                self::addToAssertionCount(1);
            }
        }
        self::assertSame([], $this->sent);
    }
}
