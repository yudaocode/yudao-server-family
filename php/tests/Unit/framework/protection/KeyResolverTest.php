<?php

declare(strict_types=1);

namespace tests\Unit\framework\protection;

use app\framework\protection\enums\TimeUnit;
use app\framework\protection\idempotent\DefaultIdempotentKeyResolver;
use app\framework\protection\idempotent\ExpressionIdempotentKeyResolver;
use app\framework\protection\idempotent\IdempotentOptions;
use app\framework\protection\idempotent\UserIdempotentKeyResolver;
use app\framework\protection\KeyContext;
use app\framework\protection\MethodArgs;
use app\framework\protection\ratelimiter\ClientIpRateLimiterKeyResolver;
use app\framework\protection\ratelimiter\DefaultRateLimiterKeyResolver;
use app\framework\protection\ratelimiter\ExpressionRateLimiterKeyResolver;
use app\framework\protection\ratelimiter\RateLimiterOptions;
use app\framework\protection\ratelimiter\ServerNodeRateLimiterKeyResolver;
use app\framework\protection\ratelimiter\UserRateLimiterKeyResolver;
use PHPUnit\Framework\TestCase;

final class KeyResolverTest extends TestCase
{
    public function testDefaultKeyIsMd5OfMethodAndArgs(): void
    {
        $context = new KeyContext('A::create', ['x', 7, null, true]);

        self::assertSame(md5('A::createx,7,,true'), (new DefaultIdempotentKeyResolver())->resolve($context, new IdempotentOptions()));
        self::assertSame(md5('A::createx,7,,true'), (new DefaultRateLimiterKeyResolver())->resolve($context, new RateLimiterOptions()));
        self::assertSame(md5('A::create'), (new DefaultIdempotentKeyResolver())->resolve(new KeyContext('A::create'), new IdempotentOptions()));
    }

    public function testUserKeyAddsUserIdAndType(): void
    {
        $context = new KeyContext('A::create', ['x'], 12, 2, '1.2.3.4');
        self::assertSame(md5('A::createx122'), (new UserIdempotentKeyResolver())->resolve($context, new IdempotentOptions()));
        self::assertSame(md5('A::createx122'), (new UserRateLimiterKeyResolver())->resolve($context, new RateLimiterOptions()));

        // 未登录时 Java 把 null 拼成 "null"
        $anonymous = new KeyContext('A::create');
        self::assertSame(md5('A::createnullnull'), (new UserIdempotentKeyResolver())->resolve($anonymous, new IdempotentOptions()));
    }

    public function testClientIpAndServerNodeKeys(): void
    {
        $context = new KeyContext('A::create', [1], null, null, '1.2.3.4');
        self::assertSame(md5('A::create11.2.3.4'), (new ClientIpRateLimiterKeyResolver())->resolve($context, new RateLimiterOptions()));
        self::assertSame(md5('A::create1null'), (new ClientIpRateLimiterKeyResolver())->resolve(new KeyContext('A::create', [1]), new RateLimiterOptions()));
        self::assertSame(md5('A::create110.0.0.1@99'), (new ServerNodeRateLimiterKeyResolver('10.0.0.1@99'))->resolve($context, new RateLimiterOptions()));
        self::assertMatchesRegularExpression('/^[0-9a-f]{32}$/', (new ServerNodeRateLimiterKeyResolver())->resolve($context, new RateLimiterOptions()));
    }

    public function testExpressionResolversUseClosureResultAsIs(): void
    {
        $expression = static fn(array $args, string $keyArg): string => $keyArg . ':' . $args[0];
        $context = new KeyContext('A::create', ['order-9']);

        self::assertSame('order:order-9', (new ExpressionIdempotentKeyResolver($expression))->resolve($context, new IdempotentOptions(keyArg: 'order')));
        self::assertSame('order:order-9', (new ExpressionRateLimiterKeyResolver($expression))->resolve($context, new RateLimiterOptions(keyArg: 'order')));
        self::assertSame('null', (new ExpressionIdempotentKeyResolver(static fn(): ?string => null))->resolve($context, new IdempotentOptions()));
    }

    public function testMethodArgsFollowJavaToString(): void
    {
        self::assertSame('', MethodArgs::join([]));
        self::assertSame('a,,1.0,2.5,true,[1, 2],{k=v, n=3}', MethodArgs::join(['a', null, 1.0, 2.5, true, [1, 2], ['k' => 'v', 'n' => 3]]));
        self::assertSame('DAYS', MethodArgs::join([TimeUnit::DAYS]));
        self::assertSame('1.5E+25,-3', MethodArgs::join([1.5e25, -3]));
        self::assertSame('stdClass{"a":1}', MethodArgs::join([(object) ['a' => 1]]));
    }

    public function testTimeUnitConversionTruncatesLikeJava(): void
    {
        self::assertSame(1_500, TimeUnit::MILLISECONDS->toMillis(1_500));
        self::assertSame(1, TimeUnit::MILLISECONDS->toSeconds(1_999));
        self::assertSame(0, TimeUnit::MILLISECONDS->toSeconds(999));
        self::assertSame(120, TimeUnit::MINUTES->toSeconds(2));
        self::assertSame(86_400, TimeUnit::DAYS->toSeconds(1));
        self::assertSame(3, TimeUnit::NANOSECONDS->toMillis(3_999_999));
    }
}
