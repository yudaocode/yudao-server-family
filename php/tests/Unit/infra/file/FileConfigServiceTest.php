<?php

declare(strict_types=1);

namespace tests\Unit\infra\file;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\db\enums\DbType;
use app\framework\redis\RedisConnection;
use app\framework\web\binding\LongList;
use app\infra\file\client\LoadedFileClients;
use app\infra\file\FileConfigRepository;
use app\infra\file\FileConfigService;
use app\infra\file\FileContentRepository;
use PHPUnit\Framework\TestCase;
use Psr\Log\NullLogger;
use think\db\PDOConnection;
use think\db\Query;

/**
 * 切换主配置、删除只在写之前校验一次，不加锁也不复查。并发时的返回值取自固定 Java 的真实 HTTP（MySQL）：校验之后目标被
 * 别的事务删除或设为主配置，三个接口都返回成功。数据库的终态由 HTTP 探针对照，这里只核对返回与执行的语句。
 */
final class FileConfigServiceTest extends TestCase
{
    public function testConcurrentChangeAfterValidationIsNotRechecked(): void
    {
        $plain = self::row(false);
        $cases = [
            '切换时目标被删除' => [static fn(FileConfigService $s) => $s->updateFileConfigMaster(1, 5), [], ['select', 'begin', 'master=0', 'master=1', 'commit']],
            '单删时目标成为主配置' => [static fn(FileConfigService $s) => $s->deleteFileConfig(1, 5), [self::row(true)], ['select', 'delete']],
            '批删时目标成为主配置' => [static fn(FileConfigService $s) => $s->deleteFileConfigList(1, new LongList([5, 6])), [self::row(true)], ['select', 'delete']],
        ];
        $actual = [];
        foreach ($cases as $name => [$call, $changed]) {
            $actual[$name] = $this->steps($call, [$plain], $changed);
        }
        self::assertSame(array_map(static fn(array $case): array => $case[2], $cases), $actual);
    }

    public function testValidationRejectsBeforeWriting(): void
    {
        foreach ([
            '切换不存在' => [static fn(FileConfigService $s) => $s->updateFileConfigMaster(1, 5), [], 1_001_006_000],
            '单删不存在' => [static fn(FileConfigService $s) => $s->deleteFileConfig(1, 5), [], 1_001_006_000],
            '单删主配置' => [static fn(FileConfigService $s) => $s->deleteFileConfig(1, 5), [self::row(true)], 1_001_006_001],
            '批删含主配置' => [static fn(FileConfigService $s) => $s->deleteFileConfigList(1, new LongList([5, 6])), [self::row(true)], 1_001_006_001],
        ] as $name => [$call, $rows, $code]) {
            self::assertSame(['select', $code], $this->steps($call, $rows, $rows), $name);
        }
    }

    /**
     * 依次执行的语句；业务异常时最后一项是错误码。第一次查询返回 $before，之后的查询返回 $after（别的事务已提交）。
     *
     * @param \Closure(FileConfigService): void $call
     * @param list<array<string, mixed>> $before
     * @param list<array<string, mixed>> $after
     * @return list<string|int>
     */
    private function steps(\Closure $call, array $before, array $after): array
    {
        $steps = [];
        $conn = $this->createStub(PDOConnection::class);
        $conn->method('getConfig')->willReturnCallback(static fn(string $name = ''): string => $name === 'type' ? DbType::MY_SQL : '');
        $conn->method('newQuery')->willReturnCallback(static fn(): Query => new Query($conn));
        $conn->method('select')->willReturnCallback(static function (Query $query) use (&$steps, $before, $after): array {
            $query->parseOptions(); // 真实连接同样先补全查询选项
            $first = !in_array('select', $steps, true);
            $steps[] = 'select';

            return $first ? $before : $after;
        });
        $conn->method('update')->willReturnCallback(static function (Query $query) use (&$steps): int {
            $data = $query->getOption('data');
            self::assertIsArray($data);
            $steps[] = isset($data['deleted']) ? 'delete' : 'master=' . json_encode($data['master'], JSON_THROW_ON_ERROR);

            return 1;
        });
        foreach (['startTrans' => 'begin', 'commit' => 'commit', 'rollback' => 'rollback'] as $method => $step) {
            $conn->method($method)->willReturnCallback(static function () use (&$steps, $step): void {
                $steps[] = $step;
            });
        }
        $config = YudaoConfig::fromEnv(['YUDAO_DATABASE_URL' => 'mysql://test:test@localhost/test', 'YUDAO_REDIS_URL' => 'redis://localhost/0']);
        $service = new FileConfigService(
            $conn,
            new FileConfigRepository($config),
            (new \ReflectionClass(FileContentRepository::class))->newInstanceWithoutConstructor(),
            new LoadedFileClients(RedisConnection::of($this->createStub(\Redis::class)), new NullLogger()),
        );
        try {
            $call($service);
        } catch (ServiceException $e) {
            $steps[] = $e->errorCode;
        }

        return $steps;
    }

    /**
     * @return array<string, mixed>
     */
    private static function row(bool $master): array
    {
        return [
            'id' => 5, 'name' => '目标', 'storage' => 1, 'master' => $master ? 1 : 0, 'remark' => null, 'create_time' => null,
            'config' => '{"@class":"cn.iocoder.yudao.module.infra.framework.file.core.client.db.DBFileClientConfig","domain":"http://a.example"}',
        ];
    }
}
