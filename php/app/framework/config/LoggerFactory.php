<?php

declare(strict_types=1);

namespace app\framework\config;

use Monolog\Formatter\LineFormatter;
use Monolog\Handler\StreamHandler;
use Monolog\Level;
use Monolog\Logger;
use Psr\Log\LoggerInterface;

/**
 * 应用日志（Monolog）：写到标准错误，一行一条 `time level=… msg=… {上下文}`。日志只记路径，不带查询串与凭据。
 */
final class LoggerFactory
{
    public static function create(string $channel, string $level): LoggerInterface
    {
        $handler = new StreamHandler('php://stderr', match ($level) {
            'debug' => Level::Debug,
            'warn' => Level::Warning,
            'error' => Level::Error,
            default => Level::Info,
        });
        $handler->setFormatter(new LineFormatter(
            "%datetime% level=%level_name% channel=%channel% msg=%message% %context%\n",
            'Y-m-d\TH:i:s.vP',
            true,
            true,
        ));

        return new Logger($channel, [$handler]);
    }
}
