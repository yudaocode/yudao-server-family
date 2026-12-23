<?php

declare(strict_types=1);

namespace tests\Unit\system\oauth2;

use app\framework\config\YudaoConfig;
use app\framework\redis\RedisConnection;
use app\system\oauth2\OAuth2ClientService;
use app\system\oauth2\OAuth2TokenRepository;
use app\system\oauth2\OAuth2TokenService;
use app\system\user\AdminUserRepository;
use app\system\user\AdminUserService;
use PHPUnit\Framework\Attributes\TestWith;
use PHPUnit\Framework\TestCase;
use Psr\Log\AbstractLogger;
use think\db\ConnectionInterface;

final class OAuth2TokenServiceTest extends TestCase
{
    /**
     * OAuth2TokenServiceImpl#removeAdminUserTokens 提交后清 Redis：失败时重试一次，仍失败只记日志，不抛给调用方。
     *
     * @param list<string> $levels
     * @param list<string> $left
     */
    #[TestWith([0, 1, [], []])]
    #[TestWith([1, 2, ['warning'], []])]
    #[TestWith([2, 2, ['warning', 'error'], ['oauth2_access_token:a', 'oauth2_access_token:b']])]
    public function testUncacheAfterCommitRetriesOnce(int $failures, int $calls, array $levels, array $left): void
    {
        $redis = new class ($failures) extends \Redis {
            /** @var array<string, string> */
            public array $data = ['oauth2_access_token:a' => '1', 'oauth2_access_token:b' => '1'];
            public int $calls = 0;

            public function __construct(private readonly int $failures)
            {
                parent::__construct();
            }

            /**
             * @param list<string>|string $key
             */
            public function del(array|string $key, string ...$other_keys): int
            {
                if (++$this->calls <= $this->failures) {
                    throw new \RedisException('连接断开');
                }
                $before = count($this->data);
                $this->data = array_diff_key($this->data, array_flip((array) $key));

                return $before - count($this->data);
            }
        };
        $logger = new class extends AbstractLogger {
            /** @var list<mixed> */
            public array $levels = [];

            public function log($level, string|\Stringable $message, array $context = []): void
            {
                $this->levels[] = $level;
            }
        };
        $config = YudaoConfig::fromEnv(['YUDAO_DATABASE_URL' => 'mysql://u:p@127.0.0.1:1/x', 'YUDAO_REDIS_URL' => 'redis://127.0.0.1:1/0']);
        $conn = self::createStub(ConnectionInterface::class);
        $service = new OAuth2TokenService(
            $conn,
            RedisConnection::of($redis),
            new OAuth2TokenRepository($config),
            new OAuth2ClientService($conn, $config),
            new AdminUserService($conn, new AdminUserRepository($config), $config),
            $config,
            $logger,
        );

        $service->uncacheAfterCommit([]);
        self::assertSame(0, $redis->calls);
        $service->uncacheAfterCommit(['a', 'b']);
        self::assertSame([$calls, $levels, $left], [$redis->calls, $logger->levels, array_keys($redis->data)]);
    }
}
