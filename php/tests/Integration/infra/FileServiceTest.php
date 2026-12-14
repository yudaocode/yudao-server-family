<?php

declare(strict_types=1);

namespace tests\Integration\infra;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\exception\ServiceException;
use app\framework\web\LongList;
use app\infra\file\FileConfigRepository;
use app\infra\file\FileConfigService;
use app\infra\file\FileContentRepository;
use app\infra\file\FileRepository;
use app\infra\file\FileService;
use tests\Integration\IntegrationTestCase;
use think\db\Raw;

/**
 * DB 存储器的字节读写，与文件删除的事务边界（php/AGENTS.md 第 13 节的收紧）。只建本用例的行，结束时逻辑删除；LOCAL
 * 存储只用本用例的临时目录。
 *
 * - DBFileClient：insert 一行内容；getContent 取编号最大的一行；delete 为 deleteByConfigIdAndPath（不填 updater）
 * - FileServiceImpl#deleteFile / deleteFileList：校验路径后删存储内容与记录
 */
final class FileServiceTest extends IntegrationTestCase
{
    private const string CLASS_PREFIX = 'cn.iocoder.yudao.module.infra.framework.file.core.client.';

    /** @var list<int> */
    private array $configs = [];

    /** @var list<int> */
    private array $files = [];

    private string $prefix = '';

    private string $temp = '';

    protected function setUp(): void
    {
        $this->prefix = 'it-file/' . self::suffix();
        $this->temp = sys_get_temp_dir() . '/yudao-it-file-' . self::suffix();
    }

    protected function tearDown(): void
    {
        $conn = self::conn();
        if ($this->configs !== []) {
            Db::table($conn, FileConfigRepository::TABLE)->whereIn('id', $this->configs)->update(['deleted' => 1, 'master' => 0]);
            Db::table($conn, FileContentRepository::TABLE)->whereIn('config_id', $this->configs)->update(['deleted' => 1]);
        }
        if ($this->files !== []) {
            Db::table($conn, FileRepository::TABLE)->whereIn('id', $this->files)->update(['deleted' => 1]);
        }
        self::removeTree($this->temp);
    }

    public function testDbClientStoresBytesAndReadsLatest(): void
    {
        $configId = $this->dbConfig();
        $client = self::make(FileConfigService::class)->getFileClient($configId);
        $bytes = implode('', array_map(chr(...), range(0, 255)));
        $path = $this->prefix . '/a b.bin';
        self::assertSame(
            'http://a.example/admin-api/infra/file/' . $configId . '/get/' . $this->prefix . '/a%20b.bin',
            $client->upload($bytes, $path, 'application/octet-stream', 7),
        );
        self::assertSame($bytes, self::read($client->open($path)));
        // 同一路径再写一行（不去重），读取取编号最大的一行
        $client->upload('second', $path, 'text/plain', 8);
        self::assertSame('second', self::read($client->open($path)));
        $rows = $this->contentRows($configId, $path);
        self::assertSame([['0', '7', '7'], ['0', '8', '8']], array_map(static fn(array $r): array => [$r['d'], $r['creator'], $r['updater']], $rows));
        // 删除该路径的全部行，不改 updater
        $client->delete($path);
        self::assertNull($client->open($path));
        self::assertSame([['1', '7'], ['1', '8']], array_map(static fn(array $r): array => [$r['d'], $r['updater']], $this->contentRows($configId, $path)));
        self::assertNull($client->open($this->prefix . '/missing'));
    }

    public function testTestFileConfigWritesBundledImage(): void
    {
        $configId = $this->dbConfig();
        $url = self::make(FileConfigService::class)->testFileConfig(7, $configId);
        $prefix = 'http://a.example/admin-api/infra/file/' . $configId . '/get/';
        self::assertMatchesRegularExpression('#^' . preg_quote($prefix, '#') . 'public/[0-9a-f]{32}\.jpg$#', $url);
        $rows = $this->contentRows($configId, substr($url, strlen($prefix)));
        self::assertCount(1, $rows);
        self::assertSame('6318848e882d8a7e7e82789d87608f684ee52d41966bfc8cad3ce15aad2b970e', $rows[0]['sha']);
        self::assertSame('7', $rows[0]['creator']);
    }

    public function testDeleteRollsBackDatabaseWhenStorageDeleteFails(): void
    {
        $dbConfig = $this->dbConfig();
        $dbPath = $this->prefix . '/db.txt';
        self::make(FileConfigService::class)->getFileClient($dbConfig)->upload('x', $dbPath, 'text/plain', 7);
        $dbFile = $this->insertFile($dbConfig, $dbPath);
        // LOCAL：记录的路径经 basePath 里的符号链接指向外部，删除时按系统异常拒绝（在 DB 部分之后执行）
        self::assertTrue(mkdir($this->temp . '/base', 0o755, true) && mkdir($this->temp . '/outside'));
        file_put_contents($this->temp . '/outside/x.txt', 'keep');
        self::assertTrue(symlink($this->temp . '/outside', $this->temp . '/base/link'));
        $localFile = $this->insertFile($this->localConfig($this->temp . '/base'), 'link/x.txt');
        try {
            self::make(FileService::class)->deleteFileList(9, new LongList([$dbFile, $localFile]));
            self::fail('LOCAL 删除失败应按系统异常');
        } catch (ServiceException $e) {
            self::fail('应按系统异常，得到业务异常 ' . $e->errorMsg);
        } catch (\RuntimeException) {
            $this->addToAssertionCount(1);
        }
        // 记录与 DB 内容一起回滚，外部文件没有被删
        self::assertSame(['0', '0'], [$this->fileRow($dbFile)['d'], $this->fileRow($localFile)['d']]);
        self::assertSame(['0'], array_column($this->contentRows($dbConfig, $dbPath), 'd'));
        self::assertSame('keep', file_get_contents($this->temp . '/outside/x.txt'));
    }

    public function testDeleteChecksAllFilesFirst(): void
    {
        $configId = $this->dbConfig();
        $path = $this->prefix . '/a.txt';
        self::make(FileConfigService::class)->getFileClient($configId)->upload('x', $path, 'text/plain', 7);
        $good = $this->insertFile($configId, $path);
        $bad = $this->insertFile($configId, '../a.txt');
        $service = self::make(FileService::class);
        try {
            $service->deleteFileList(9, new LongList([$good, $bad]));
            self::fail('后一条路径不合法应整体拒绝');
        } catch (ServiceException $e) {
            self::assertSame(1_001_003_003, $e->errorCode);
        }
        self::assertSame('0', $this->fileRow($good)['d']);
        self::assertSame(['0'], array_column($this->contentRows($configId, $path), 'd'));

        // 合法的部分：记录填 updater，内容逻辑删除
        $service->deleteFile(9, $good);
        $row = $this->fileRow($good);
        self::assertSame(['1', '9'], [$row['d'], $row['updater']]);
        self::assertSame(['1'], array_column($this->contentRows($configId, $path), 'd'));
        try {
            $service->deleteFile(9, $good);
            self::fail('已删除的文件应报不存在');
        } catch (ServiceException $e) {
            self::assertSame(1_001_003_001, $e->errorCode);
        }
    }

    /**
     * 外置存储登记失败的补偿（php/AGENTS.md 第 9 节）：URL 超出 infra_file.url 的长度让登记失败，刚写入的 LOCAL 文件被
     * 删除；同一路径已有在用记录时保留。临时把本用例的 LOCAL 配置设为主配置，结束时恢复。
     */
    public function testUploadCompensatesWhenRecordInsertFails(): void
    {
        $conn = self::conn();
        $configId = $this->localConfig($this->temp . '/base', 'http://a.example/' . str_repeat('d', 1100));
        $masters = array_map(static fn(mixed $id): int => (int) $id, Db::table($conn, FileConfigRepository::TABLE)
            ->where('master', '=', 1)->where('deleted', '=', 0)->column('id'));
        Db::table($conn, FileConfigRepository::TABLE)->whereIn('id', $masters)->update(['master' => 0]);
        Db::table($conn, FileConfigRepository::TABLE)->where('id', '=', $configId)->update(['master' => 1]);
        try {
            $service = self::make(FileService::class);
            $directory = 'it-comp-' . self::suffix();
            self::assertNotInstanceOf(ServiceException::class, self::failure(static fn() => $service->createFile(7, 'a.txt', 'one', $directory)));
            self::assertSame([], glob($this->temp . '/base/' . $directory . '/*/a.txt'));

            // 同一路径已有在用记录：覆盖写入的对象是共用的，登记失败时保留
            $path = $directory . '/' . self::make(YudaoConfig::class)->now()->format('Ymd') . '/a.txt';
            $this->insertFile($configId, $path);
            self::assertNotInstanceOf(ServiceException::class, self::failure(static fn() => $service->createFile(7, 'a.txt', 'two', $directory)));
            self::assertSame('two', file_get_contents($this->temp . '/base/' . $path));
        } finally {
            Db::table($conn, FileConfigRepository::TABLE)->where('id', '=', $configId)->update(['master' => 0]);
            Db::table($conn, FileConfigRepository::TABLE)->whereIn('id', $masters)->update(['master' => 1]);
        }
    }

    public function testDeleteListEmptyAndNullOnly(): void
    {
        $service = self::make(FileService::class);
        // 只有 null 成员（如 `ids=,`）：匹配不到行，成功
        $service->deleteFileList(9, new LongList([], 0));
        // 空集合：MyBatis 拼出 `IN ()`，按系统异常
        $this->expectException(\RuntimeException::class);
        $service->deleteFileList(9, new LongList([]));
    }

    private function dbConfig(): int
    {
        return $this->insertConfig(1, '{"@class":"' . self::CLASS_PREFIX . 'db.DBFileClientConfig","domain":"http://a.example"}');
    }

    private function localConfig(string $basePath, string $domain = 'http://a.example'): int
    {
        return $this->insertConfig(10, (string) json_encode([
            '@class' => self::CLASS_PREFIX . 'local.LocalFileClientConfig', 'basePath' => $basePath, 'domain' => $domain,
        ], JSON_UNESCAPED_SLASHES));
    }

    /**
     * @param \Closure(): mixed $action
     */
    private static function failure(\Closure $action): \Throwable
    {
        try {
            $action();
        } catch (\Throwable $e) {
            return $e;
        }
        self::fail('应抛出异常');
    }

    private function insertConfig(int $storage, string $config): int
    {
        $id = self::make(FileConfigRepository::class)->insert(self::conn(), [
            'name' => 'it-file-' . self::suffix(), 'storage' => $storage, 'remark' => null, 'master' => 0, 'config' => $config,
        ], 1);
        $this->configs[] = $id;

        return $id;
    }

    private function insertFile(int $configId, string $path): int
    {
        $id = (int) Db::table(self::conn(), FileRepository::TABLE)->insertGetId([
            'config_id' => $configId, 'name' => basename($path), 'path' => $path, 'url' => 'http://a.example/' . $path,
            'type' => 'text/plain', 'size' => 1,
        ]);
        $this->files[] = $id;

        return $id;
    }

    /**
     * @return array<string, mixed>
     */
    private function fileRow(int $id): array
    {
        $row = Db::table(self::conn(), FileRepository::TABLE)->where('id', '=', $id)->field(new Raw('CAST(deleted AS SIGNED) AS d, updater'))->find();
        self::assertIsArray($row);

        return array_map(static fn(mixed $v): ?string => $v === null ? null : (string) $v, $row);
    }

    /**
     * @return list<array<string, ?string>>
     */
    private function contentRows(int $configId, string $path): array
    {
        $rows = Db::table(self::conn(), FileContentRepository::TABLE)->where('config_id', '=', $configId)->where('path', '=', $path)
            ->field(new Raw('CAST(deleted AS SIGNED) AS d, creator, updater, SHA2(content, 256) AS sha'))->order('id')->select()->toArray();

        return array_values(array_map(
            static fn(array $row): array => array_map(static fn(mixed $v): ?string => $v === null ? null : (string) $v, $row),
            $rows,
        ));
    }

    private static function read(mixed $stream): string
    {
        self::assertIsResource($stream);
        $content = stream_get_contents($stream);
        fclose($stream);
        self::assertIsString($content);

        return $content;
    }

    private static function removeTree(string $path): void
    {
        if (is_link($path) || is_file($path)) {
            unlink($path);

            return;
        }
        if (!is_dir($path)) {
            return;
        }
        foreach (array_diff((array) scandir($path), ['.', '..']) as $entry) {
            self::removeTree($path . '/' . $entry);
        }
        rmdir($path);
    }
}
