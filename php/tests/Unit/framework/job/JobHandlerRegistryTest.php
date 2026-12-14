<?php

declare(strict_types=1);

namespace tests\Unit\framework\job;

use app\framework\job\JobHandler;
use app\framework\job\JobHandlerRegistry;
use PHPUnit\Framework\TestCase;

final class JobHandlerRegistryTest extends TestCase
{
    public function testLookup(): void
    {
        $a = $this->handler('aJob');
        $b = $this->handler('bJob');
        $registry = new JobHandlerRegistry([$a, $b]);

        self::assertTrue($registry->has('aJob'));
        self::assertFalse($registry->has('AJob'), '处理器名区分大小写（Bean 名）');
        self::assertFalse($registry->has('tokenCleanJob'));
        self::assertSame($b, $registry->get('bJob'));
        self::assertNull($registry->get('cJob'));
        self::assertSame(['aJob', 'bJob'], $registry->names());
    }

    public function testDuplicateNameIsRejected(): void
    {
        $this->expectException(\LogicException::class);
        new JobHandlerRegistry([$this->handler('aJob'), $this->handler('aJob')]);
    }

    private function handler(string $name): JobHandler
    {
        return new class ($name) implements JobHandler {
            public function __construct(private readonly string $name) {}

            public function name(): string
            {
                return $this->name;
            }

            public function execute(?string $param): ?string
            {
                return null;
            }
        };
    }
}
