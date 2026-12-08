<?php

declare(strict_types=1);

// 容器绑定：framework 定义的接口由 system 实现，在这里注入（php/AGENTS.md 第 3 节）。
// FPM 下容器按请求创建，以下实例在一次请求内共享，随请求结束释放。

use app\framework\apilog\ApiLogWriter;
use app\framework\captcha\CaptchaEngine;
use app\framework\captcha\CaptchaStore;
use app\framework\config\YudaoConfig;
use app\framework\db\ConnectionFactory;
use app\framework\log\LoggerFactory;
use app\framework\operatelog\OperateLogWriter;
use app\framework\redis\RedisConnection;
use app\framework\security\SecurityBackend;
use app\framework\web\ExceptionHandle;
use app\framework\web\HttpRequest;
use app\infra\logger\ApiLogService;
use app\system\logger\OperateLogService;
use app\system\security\SystemSecurityBackend;
use app\system\sms\client\SmsClientOptions;
use Psr\Log\LoggerInterface;
use think\db\ConnectionInterface;

return [
    'think\Request' => HttpRequest::class,
    'think\exception\Handle' => ExceptionHandle::class,
    YudaoConfig::class => static function (): YudaoConfig {
        $config = YudaoConfig::fromEnv();
        date_default_timezone_set($config->timeZone);

        return $config;
    },
    LoggerInterface::class => static fn(YudaoConfig $config): LoggerInterface => LoggerFactory::create('http', $config->logLevel),
    ConnectionInterface::class => static fn(YudaoConfig $config): ConnectionInterface => ConnectionFactory::connect($config),
    // Redis 按需连接：不用 Redis 的接口不受 Redis 故障影响（RedisConnection）
    RedisConnection::class => static fn(YudaoConfig $config): RedisConnection => new RedisConnection($config),
    SecurityBackend::class => SystemSecurityBackend::class,
    OperateLogWriter::class => OperateLogService::class,
    ApiLogWriter::class => ApiLogService::class,
    // 短信渠道客户端：curl 传输、服务时区（回调里 Java LocalDateTime 的墙上时间）
    SmsClientOptions::class => static fn(YudaoConfig $config): SmsClientOptions => SmsClientOptions::defaults($config->zone()),
    CaptchaEngine::class => static fn(YudaoConfig $config, RedisConnection $redis): CaptchaEngine => new CaptchaEngine(
        $config->captchaType,
        $config->captchaWaterMark,
        new CaptchaStore($redis),
    ),
];
