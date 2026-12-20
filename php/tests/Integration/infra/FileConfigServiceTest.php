<?php

declare(strict_types=1);

namespace tests\Integration\infra;

use app\framework\common\exception\ServiceException;
use app\framework\db\Db;
use app\framework\db\Transactions;
use app\framework\web\binding\LongList;
use app\framework\web\PageParam;
use app\infra\file\FileConfigDO;
use app\infra\file\FileConfigRepository;
use app\infra\file\FileConfigSaveReqVO;
use app\infra\file\FileConfigService;
use tests\Integration\IntegrationTestCase;
use think\db\ConnectionInterface;

/**
 * 文件配置的批删锁定范围与空白历史配置（第九阶段独立评审 P2、P3）。只建本用例的行，结束时逻辑删除，不改已有行。
 *
 * - FileConfigServiceImpl#deleteFileConfigList：selectByIds 后任一主配置整体拒绝，不存在的编号忽略；PHP 在同一 READ
 *   COMMITTED 事务里锁住全部未删除行后，只对锁集合里的请求编号判定与删除。
 * - MyBatis-Plus 3.5.18.1 AbstractJsonTypeHandler：`StringUtils.isBlank(json) ? null : parse(json)`。
 */
final class FileConfigServiceTest extends IntegrationTestCase
{
    private const string DB_CONFIG = '{"@class":"cn.iocoder.yudao.module.infra.framework.file.core.client.db.DBFileClientConfig",'
        . '"domain":"http://a.example"}';

    /** @var list<int> */
    private array $created = [];

    protected function tearDown(): void
    {
        if ($this->created !== []) {
            Db::table(self::conn(), FileConfigRepository::TABLE)->whereIn('id', $this->created)->update(['deleted' => 1, 'master' => 0]);
        }
    }

    public function testDeleteListActsOnLockedExistingRows(): void
    {
        $conn = self::conn();
        $repository = self::make(FileConfigRepository::class);
        $service = self::make(FileConfigService::class);
        $name = 'it-file-config-' . self::suffix();
        $first = $this->insert($name, self::DB_CONFIG);
        $blank = $this->insert($name, " \t\n");
        $deleted = $this->insert($name, self::DB_CONFIG);
        $repository->deleteByIds($conn, [$deleted], 7);
        $deletedBefore = $this->row($deleted);
        $missing = (int) Db::table($conn, FileConfigRepository::TABLE)->max('id') + 100_000;

        // 锁集合：全部未删除的行（含空白历史配置的行），不含已删除与不存在的编号
        $locked = Transactions::run($conn, static fn(ConnectionInterface $c): array => $repository->lockAll($c), Transactions::READ_COMMITTED);
        self::assertArrayHasKey($first, $locked);
        self::assertArrayHasKey($blank, $locked);
        self::assertArrayNotHasKey($deleted, $locked);
        self::assertArrayNotHasKey($missing, $locked);
        $request = [$missing, $first, $deleted, $blank, $first];
        self::assertSame([$first, $blank], FileConfigService::lockedTargets($locked, $request));

        $service->deleteFileConfigList(9, new LongList($request));
        foreach ([$first, $blank] as $id) {
            $row = $this->row($id);
            self::assertTrue(Db::bit($row['deleted']), (string) $id);
            self::assertSame('9', $row['updater']);
        }
        // 已删除的行不再被改写，不存在的编号没有写出行
        self::assertSame($deletedBefore, $this->row($deleted));
        self::assertNull(Db::table($conn, FileConfigRepository::TABLE)->where('id', '=', $missing)->find());
        // 全部编号都不在锁集合里：成功、无写入
        $service->deleteFileConfigList(9, new LongList([$missing, $deleted]));
        self::assertSame($deletedBefore, $this->row($deleted));
    }

    public function testDeleteListRejectsBatchWithMaster(): void
    {
        $service = self::make(FileConfigService::class);
        $name = 'it-file-config-master-' . self::suffix();
        $plain = $this->insert($name, self::DB_CONFIG);
        $master = $this->insert($name, self::DB_CONFIG, true);
        try {
            $service->deleteFileConfigList(9, new LongList([$plain, $master]));
            self::fail('含主配置的批删应整体拒绝');
        } catch (ServiceException $e) {
            self::assertSame(1_001_006_001, $e->errorCode);
        }
        self::assertFalse(Db::bit($this->row($plain)['deleted']));
        self::assertFalse(Db::bit($this->row($master)['deleted']));
    }

    public function testBlankStoredConfigIsReadAsNull(): void
    {
        $service = self::make(FileConfigService::class);
        $name = 'it-file-config-blank-' . self::suffix();
        // 空串、ASCII 空白、全角空格（Character.isWhitespace 为真的 Unicode 空格）
        $ids = [];
        foreach (['', ' ', "\t\r\n", "\u{3000}\u{2003}"] as $blank) {
            $id = $this->insert($name, $blank);
            $ids[] = $id;
            $found = $service->getFileConfig($id);
            self::assertNotNull($found, bin2hex($blank));
            self::assertNull($found->config);
            self::assertNull($found->toRespVO()['config']);
        }
        [$total, $rows] = $service->getFileConfigPage(new PageParam(1, 10), $name, null, [null, null]);
        self::assertSame(4, $total);
        self::assertSame(array_reverse($ids), array_map(static fn(FileConfigDO $row): int => $row->id, $rows));

        // 可修改：按库里的 storage 解析请求的 config，写回正常 JSON
        $service->updateFileConfig(9, new FileConfigSaveReqVO($ids[0], $name, 1, (object) ['domain' => 'http://b.example'], null));
        self::assertSame('http://b.example', $service->getFileConfig($ids[0])?->config?->string('domain'));
        // 可删除（单删与批删）
        $service->deleteFileConfig(9, $ids[1]);
        $service->deleteFileConfigList(9, new LongList([$ids[2], $ids[3]]));
        foreach (array_slice($ids, 1) as $id) {
            self::assertTrue(Db::bit($this->row($id)['deleted']));
        }
    }

    public function testNonWhitespaceInvalidConfigStillFails(): void
    {
        $service = self::make(FileConfigService::class);
        // U+00A0 不是 Character.isWhitespace：不算空白，交给解析后失败（系统异常）
        foreach (["\u{00A0}", '{', 'null'] as $text) {
            $id = $this->insert('it-file-config-bad-' . self::suffix(), $text);
            try {
                $service->getFileConfig($id);
                self::fail('非空白的坏配置应解析失败：' . bin2hex($text));
            } catch (ServiceException $e) {
                self::fail('应按系统异常，得到业务异常 ' . $e->errorMsg);
            } catch (\RuntimeException) {
                $this->addToAssertionCount(1);
            }
        }
    }

    private function insert(string $name, string $config, bool $master = false): int
    {
        $id = self::make(FileConfigRepository::class)->insert(self::conn(), [
            'name' => $name, 'storage' => 1, 'remark' => null, 'master' => $master ? 1 : 0, 'config' => $config,
        ], 1);
        $this->created[] = $id;

        return $id;
    }

    /**
     * @return array<string, mixed>
     */
    private function row(int $id): array
    {
        $row = Db::table(self::conn(), FileConfigRepository::TABLE)->where('id', '=', $id)->find();
        self::assertIsArray($row);

        return $row;
    }
}
