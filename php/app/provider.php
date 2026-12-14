<?php

declare(strict_types=1);

// 容器绑定：framework 定义的接口由 system 实现，在这里注入（php/AGENTS.md 第 3 节）。
// FPM 下容器按请求创建，以下实例在一次请求内共享，随请求结束释放。

use app\framework\apilog\ApiLogWriter;
use app\framework\captcha\CaptchaEngine;
use app\framework\captcha\CaptchaStore;
use app\framework\config\YudaoConfig;
use app\framework\db\ConnectionFactory;
use app\framework\job\JobHandlerRegistry;
use app\framework\log\LoggerFactory;
use app\framework\operatelog\OperateLogWriter;
use app\framework\redis\RedisConnection;
use app\framework\security\SecurityBackend;
use app\framework\web\ExceptionHandle;
use app\framework\web\HttpRequest;
use app\infra\job\AccessLogCleanJob;
use app\infra\job\ErrorLogCleanJob;
use app\infra\job\JobLogCleanJob;
use app\infra\logger\ApiLogService;
use app\system\logger\OperateLogService;
use app\system\security\SystemSecurityBackend;
use app\system\sms\client\SmsClientOptions;
use app\system\social\provider\CurlSocialHttp;
use app\system\social\provider\RedisSocialStateStore;
use app\system\social\provider\SocialPlatformClient;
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
    // 社交平台客户端：curl 传输、Redis 存授权 state；测试开关 YUDAO_SOCIAL_API_BASE_OVERRIDE 把平台请求改发到本机替身
    SocialPlatformClient::class => static function (YudaoConfig $config, RedisConnection $redis, LoggerInterface $logger): SocialPlatformClient {
        if ($config->socialApiBaseOverride !== '') {
            $logger->warning('[social] 社交平台请求改发到测试替身（YUDAO_SOCIAL_API_BASE_OVERRIDE，只供测试）', ['base' => $config->socialApiBaseOverride]);
        }

        return new SocialPlatformClient(new CurlSocialHttp(), new RedisSocialStateStore($redis), $logger, $config->socialApiBaseOverride);
    },
    // 定时任务处理器：对应 Java 里实现了 JobHandler 的 Spring Bean，按 Bean 名（infra_job.handler_name）登记。
    // 只登记已实现的：infra 的三个清理任务；system 的 tokenCleanJob、demoJob 与其它模块的处理器没有实现，不登记
    JobHandlerRegistry::class => static fn(JobLogCleanJob $jobLog, AccessLogCleanJob $accessLog, ErrorLogCleanJob $errorLog): JobHandlerRegistry => new JobHandlerRegistry([
        $jobLog,
        $accessLog,
        $errorLog,
    ]),
    CaptchaEngine::class => static fn(YudaoConfig $config, RedisConnection $redis): CaptchaEngine => new CaptchaEngine(
        $config->captchaType,
        $config->captchaWaterMark,
        new CaptchaStore($redis),
    ),
];
