<?php

declare(strict_types=1);

namespace app\infra\file\client;

use app\framework\redis\RedisConnection;
use Psr\Log\LoggerInterface;

/**
 * 本实例构造过哪些文件存储器（Java FileClientFactoryImpl#clients）。
 *
 * Java 的客户端放在进程内的 Map 里，只增不减：用过的配置删除后，已有的文件仍能下载、删除，重启后才失效。PHP-FPM 的请求
 * 之间不共享内存，这里只在 Redis 记「哪个实例按哪份配置构造过」，不存配置与口令；配置仍从逻辑删除的行读出，与记下的
 * 指纹一致才算构造过。实例是一次 PHP-FPM 启动（主机名加启动时间），重启后要重新构造，与 Java 一致。
 */
final class LoadedFileClients
{
    private const string KEY = 'file_client:';

    /** 每次使用都续期；超过这个时间没用过的按没有构造过处理，旧实例的记录也随之清掉。 */
    private const int TTL_SECONDS = 30 * 86400;

    /** 不进指纹的口令字段：指纹能离线穷举，不能由口令算出。只改口令时由 forget 清掉记录。 */
    private const array SECRETS = ['password' => true, 'accessSecret' => true];

    public function __construct(
        private readonly RedisConnection $redis,
        private readonly LoggerInterface $logger,
        private ?string $instance = null,
    ) {}

    /**
     * 记下本实例按这份配置构造过客户端。写不进 Redis 不影响这次文件操作，只是配置删除后不能再用。
     */
    public function add(int $id, FileClientConfig $config): void
    {
        $this->quietly($id, function (\Redis $redis) use ($id, $config): void {
            $redis->hSet(self::KEY . $id, $this->instance(), self::fingerprint($config));
            $redis->expire(self::KEY . $id, self::TTL_SECONDS);
        });
    }

    /**
     * 本实例是否按这份配置构造过客户端；读不到 Redis 时抛异常，按系统异常。
     */
    public function contains(int $id, FileClientConfig $config): bool
    {
        return $this->redis->run(fn(\Redis $redis): mixed => $redis->hGet(self::KEY . $id, $this->instance()))
            === self::fingerprint($config);
    }

    /**
     * 配置修改后，改过的内容还没有构造过客户端。
     */
    public function forget(int $id): void
    {
        $this->quietly($id, static function (\Redis $redis) use ($id): void {
            $redis->del(self::KEY . $id);
        });
    }

    /**
     * @param \Closure(\Redis): void $command
     */
    private function quietly(int $id, \Closure $command): void
    {
        try {
            $this->redis->run($command);
        } catch (\Throwable $e) {
            $this->logger->warning('记录文件客户端失败', ['configId' => $id, 'exception' => $e::class]);
        }
    }

    private function instance(): string
    {
        if ($this->instance === null) {
            // 命令行的常驻进程没有 FPM 状态，每个进程各算一个实例
            $status = function_exists('fpm_get_status') ? fpm_get_status() : false;
            $this->instance = gethostname() . ':' . ($status === false ? bin2hex(random_bytes(8)) : $status['start-time']);
        }

        return $this->instance;
    }

    private static function fingerprint(FileClientConfig $config): string
    {
        return hash('sha256', serialize([$config->storage, $config->className, array_diff_key($config->values, self::SECRETS)]));
    }
}
