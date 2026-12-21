<?php

declare(strict_types=1);

namespace tests\Unit\framework\websocket;

use app\framework\websocket\message_bus\channel\PushMessage;
use app\framework\websocket\message_bus\PushBus;
use PHPUnit\Framework\TestCase;

final class PushBusTest extends TestCase
{
    public function testBothWireFormatsPreserveRecipients(): void
    {
        foreach (['websocket', 'sse'] as $protocol) {
            foreach (['redis', 'rabbitmq', 'rocketmq', 'kafka'] as $sender) {
                $bus = new PushBus($protocol, $sender);
                foreach ([null, 9007199254740993] as $userId) {
                    $message = PushMessage::create($protocol, 1, 2, $userId, 'notice-push', '{"id":1}');
                    $json = $bus->encode($message);
                    self::assertEquals($message, $bus->decode($json));
                    $wire = json_decode($json, true, 8, JSON_THROW_ON_ERROR);
                    if ($sender === 'redis') {
                        self::assertSame('1', $wire['headers']['tenant-id']);
                        if ($protocol === 'sse') {
                            $wire = $wire['message'];
                        }
                    }
                    self::assertSame($userId === null ? null : (string) $userId, $wire['userId']);
                    self::assertSame('notice-push', $wire['messageType']);
                    self::assertSame('{"id":1}', $wire['messageContent']);
                }
            }
        }
    }

    public function testInvalidRecipientsNeverBecomeBroadcasts(): void
    {
        $bus = new PushBus('websocket', 'kafka');
        $message = PushMessage::create('websocket', 1, 2, 3, 'demo', '{}');
        $wire = json_decode($bus->encode($message), true, 8, JSON_THROW_ON_ERROR);
        foreach (['tenantId' => null, 'userId' => 'invalid', 'sessionId' => 'other'] as $field => $value) {
            self::assertNull($bus->decode(json_encode([$field => $value] + $wire, JSON_THROW_ON_ERROR)));
        }
    }
}
