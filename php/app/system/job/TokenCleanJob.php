<?php

declare(strict_types=1);

namespace app\system\job;

use app\framework\job\JobHandler;
use app\system\oauth2\OAuth2TokenService;
use Psr\Log\LoggerInterface;

/**
 * Java TokenCleanJob（@TenantIgnore）：先清刷新令牌、再清访问令牌，物理删除过期 14 天的行，每批 100 条，不分租户。
 */
final class TokenCleanJob implements JobHandler
{
    private const int RETAIN_DAY = 14;

    private const int DELETE_LIMIT = 100;

    public function __construct(
        private readonly OAuth2TokenService $tokens,
        private readonly LoggerInterface $logger,
    ) {}

    public function name(): string
    {
        return 'tokenCleanJob';
    }

    public function execute(?string $param): string
    {
        $refreshCount = $this->tokens->cleanRefreshToken(self::RETAIN_DAY, self::DELETE_LIMIT);
        $this->logger->info('[execute][定时执行清理刷新令牌数量 (' . $refreshCount . ') 个]');
        $accessCount = $this->tokens->cleanAccessToken(self::RETAIN_DAY, self::DELETE_LIMIT);
        $this->logger->info('[execute][定时执行清理访问令牌数量 (' . $accessCount . ') 个]');

        return '定时执行清理刷新令牌数量 ' . $refreshCount . ' 个，访问令牌数量 ' . $accessCount . ' 个';
    }
}
