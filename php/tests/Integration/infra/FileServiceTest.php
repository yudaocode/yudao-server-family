<?php

declare(strict_types=1);

namespace tests\Integration\infra;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\binding\LongList;
use app\infra\file\FileConfigRepository;
use app\infra\file\FileConfigService;
use app\infra\file\FileContentRepository;
use app\infra\file\FileRepository;
use app\infra\file\FileService;
use tests\Integration\IntegrationTestCase;
use think\db\PDOConnection;
use think\db\Raw;

/**
 * DB 存储器的字节读写，与文件上传、删除的顺序。只建本用例的行，结束时逻辑删除；LOCAL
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

    /** @var array{process: resource, stdout: resource, stderr: resource}|null 进行中的上传子进程 */
    private ?array $child = null;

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

    /** 中途删除内容失败：前面的内容已删、后面的不动，记录全部保留。 */
    public function testDeleteListStopsWhenStorageDeleteFails(): void
    {
        $dbConfig = $this->dbConfig();
        [$first, $firstFile] = $this->storedFile($dbConfig, 'first.txt');
        // LOCAL：记录的路径经 basePath 里的符号链接指向外部，删除时按系统异常拒绝
        self::assertTrue(mkdir($this->temp . '/base', 0o755, true) && mkdir($this->temp . '/outside'));
        file_put_contents($this->temp . '/outside/x.txt', 'keep');
        self::assertTrue(symlink($this->temp . '/outside', $this->temp . '/base/link'));
        $localFile = $this->insertFile($this->localConfig($this->temp . '/base'), 'link/x.txt');
        [$last, $lastFile] = $this->storedFile($dbConfig, 'last.txt');
        $service = self::make(FileService::class);

        $e = self::failure(static fn() => $service->deleteFileList(9, new LongList([$firstFile, $localFile, $lastFile])));
        self::assertSame('本地存储路径越出 basePath', $e->getMessage());
        self::assertSame(['0', '0', '0'], array_map(fn(int $id): ?string => $this->fileRow($id)['d'], [$firstFile, $localFile, $lastFile]));
        self::assertSame(['1'], array_column($this->contentRows($dbConfig, $first), 'd'));
        self::assertSame(['0'], array_column($this->contentRows($dbConfig, $last), 'd'));

        // 单个删除失败同样保留记录，外部文件没有被删
        self::assertSame('本地存储路径越出 basePath', self::failure(static fn() => $service->deleteFile(9, $localFile))->getMessage());
        self::assertSame('0', $this->fileRow($localFile)['d']);
        self::assertSame('keep', file_get_contents($this->temp . '/outside/x.txt'));
    }

    /** 逐个校验：后一条路径不合法时，前一条的内容已删，记录全部保留；去掉不合法的记录后可以再删。 */
    public function testDeleteListStopsAtInvalidPath(): void
    {
        $configId = $this->dbConfig();
        [$good, $goodFile] = $this->storedFile($configId, 'good.txt');
        $badFile = $this->insertFile($configId, '../a.txt');
        [$last, $lastFile] = $this->storedFile($configId, 'last.txt');
        $service = self::make(FileService::class);

        $e = self::failure(static fn() => $service->deleteFileList(9, new LongList([$goodFile, $badFile, $lastFile])));
        self::assertInstanceOf(ServiceException::class, $e);
        self::assertSame(1_001_003_003, $e->errorCode);
        self::assertSame(['0', '0', '0'], array_map(fn(int $id): ?string => $this->fileRow($id)['d'], [$goodFile, $badFile, $lastFile]));
        self::assertSame(['1'], array_column($this->contentRows($configId, $good), 'd'));
        self::assertSame(['0'], array_column($this->contentRows($configId, $last), 'd'));

        // 全部成功后才删记录，填 updater；内容已经删过的也算成功
        $service->deleteFileList(9, new LongList([$goodFile, $lastFile]));
        foreach ([$goodFile, $lastFile] as $id) {
            $row = $this->fileRow($id);
            self::assertSame(['1', '9'], [$row['d'], $row['updater']]);
        }
        self::assertSame(['1'], array_column($this->contentRows($configId, $last), 'd'));
        $e = self::failure(static fn() => $service->deleteFile(9, $goodFile));
        self::assertInstanceOf(ServiceException::class, $e);
        self::assertSame(1_001_003_001, $e->errorCode);
    }

    /**
     * 在 DB 存储器写入内容并登记记录。
     *
     * @return array{0: string, 1: int} 路径与记录编号
     */
    private function storedFile(int $configId, string $name): array
    {
        $path = $this->prefix . '/' . $name;
        self::make(FileConfigService::class)->getFileClient($configId)->upload('x', $path, 'text/plain', 7);

        return [$path, $this->insertFile($configId, $path)];
    }

    /**
     * 外置存储登记失败时保留对象（同 Java，php/AGENTS.md 第 9 节）：URL 超出 infra_file.url 的长度让登记失败，按系统
     * 异常，刚写入的 LOCAL 文件留下、没有记录。
     */
    public function testUploadKeepsObjectWhenRecordInsertFails(): void
    {
        $configId = $this->localConfig($this->temp . '/base', 'http://a.example/' . str_repeat('d', 2100));
        $this->withMaster($configId, function (): void {
            $directory = 'it-keep-' . self::suffix();
            $service = self::make(FileService::class);
            self::assertNotInstanceOf(ServiceException::class, self::failure(static fn() => $service->createFile(7, 'a.txt', 'one', $directory)));
            $path = $directory . '/' . self::make(YudaoConfig::class)->now()->format('Ymd') . '/a.txt';
            self::assertSame('one', file_get_contents($this->temp . '/base/' . $path));
            self::assertSame(0, Db::table(self::conn(), FileRepository::TABLE)->where('path', '=', $path)->count());
        });
    }

    /** DB 存储器也是先写内容再登记，没有事务：登记失败时内容行留下、没有记录。 */
    public function testUploadKeepsDbContentWhenRecordInsertFails(): void
    {
        $configId = $this->dbConfig();
        $this->withMaster($configId, function () use ($configId): void {
            $directory = 'it-keep-' . self::suffix();
            // 超出 infra_file.name 的 256，路径没有超出内容表的 512
            $name = str_repeat('a', 300) . '.txt';
            $service = self::make(FileService::class);
            self::assertNotInstanceOf(ServiceException::class, self::failure(static fn() => $service->createFile(7, $name, 'one', $directory)));
            $path = $directory . '/' . self::make(YudaoConfig::class)->now()->format('Ymd') . '/' . $name;
            self::assertSame([['0', '7', hash('sha256', 'one')]], array_map(
                static fn(array $r): array => [$r['d'], $r['creator'], $r['sha']],
                $this->contentRows($configId, $path),
            ));
            self::assertSame(0, Db::table(self::conn(), FileRepository::TABLE)->where('path', '=', $path)->count());
            self::assertSame([$name, 'one'], $service->getFileContent($configId, $path));
        });
    }

    /**
     * 同一配置同一天同名的两次上传共用对象路径。用触发器与命名锁固定顺序：上传 B（子进程，独立连接）写入对象后在登记
     * 前停住；上传 A 覆盖写入后登记失败；再放行 B。A 的失败不能删掉 B 写过的对象：B 登记成功，按记录仍能下载（内容是
     * 最后写入的 A，同一路径覆盖与 Java 相同）。补偿删除的旧实现在这一顺序下会删除对象，B 的记录下载为 404。
     */
    public function testFailedUploadKeepsObjectOfSameNameUploadAwaitingRecord(): void
    {
        self::onlyMySql('并发顺序靠 MySQL 触发器里的 GET_LOCK 闸门与 PROCESSLIST 的 User lock 固定；上传与登记的顺序与数据库方言无关');
        $conn = self::conn();
        self::assertInstanceOf(PDOConnection::class, $conn);
        $configId = $this->localConfig($this->temp . '/base');
        $directory = 'it-order-' . self::suffix();
        $path = $directory . '/' . self::make(YudaoConfig::class)->now()->format('Ymd') . '/a.txt';
        $lock = 'it-file-order-' . self::suffix();
        $trigger = 'it_file_order_' . self::suffix();
        // B（5 字节）登记前等命名锁；A（3 字节）登记时报错。只匹配本用例的路径
        $conn->execute('CREATE TRIGGER `' . $trigger . '` BEFORE INSERT ON ' . FileRepository::TABLE . ' FOR EACH ROW BEGIN '
            . 'IF NEW.path = ' . self::literal($path) . ' THEN '
            . 'IF NEW.size = 5 THEN DO GET_LOCK(' . self::literal($lock) . ', 60); DO RELEASE_LOCK(' . self::literal($lock) . '); '
            . "ELSEIF NEW.size = 3 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'it-file-order'; END IF; END IF; END");
        try {
            self::assertSame(1, (int) $conn->query('SELECT GET_LOCK(?, 0) AS v', [$lock])[0]['v']);
            $this->withMaster($configId, function () use ($conn, $configId, $directory, $path, $lock): void {
                $child = $this->child = self::startChild($directory, 'a.txt', 'bbbbb');
                self::waitUntil(fn(): bool => @file_get_contents($this->temp . '/base/' . $path) === 'bbbbb'
                    // 子进程的登记停在触发器的 GET_LOCK 上（普通账号只看得到自己的会话，不需要 PROCESS 权限）
                    && (int) $conn->query("SELECT COUNT(*) AS c FROM information_schema.PROCESSLIST WHERE STATE = 'User lock' "
                        . 'AND ID <> CONNECTION_ID()')[0]['c'] === 1, $child);

                $service = self::make(FileService::class);
                self::assertNotInstanceOf(ServiceException::class, self::failure(static fn() => $service->createFile(7, 'a.txt', 'aaa', $directory)));
                self::assertSame('aaa', file_get_contents($this->temp . '/base/' . $path));

                $conn->query('SELECT RELEASE_LOCK(?) AS v', [$lock]);
                $this->child = null;
                $result = self::finishChild($child);
                self::assertSame(['url' => 'http://a.example/admin-api/infra/file/' . $configId . '/get/' . $path], $result);
                $records = Db::table($conn, FileRepository::TABLE)->where('config_id', '=', $configId)->where('path', '=', $path)
                    ->where('deleted', '=', 0)->column('size');
                self::assertSame(['5'], array_map(static fn(mixed $size): string => (string) $size, $records));
                self::assertSame(['a.txt', 'aaa'], $service->getFileContent($configId, $path));
                foreach (Db::table($conn, FileRepository::TABLE)->where('path', '=', $path)->column('id') as $id) {
                    $this->files[] = (int) $id;
                }
            });
        } finally {
            $conn->query('SELECT RELEASE_LOCK(?) AS v', [$lock]);
            if ($this->child !== null) {
                // 用例中途失败：放行后等子进程结束，不再断言它的结果
                fclose($this->child['stdout']);
                fclose($this->child['stderr']);
                proc_close($this->child['process']);
                $this->child = null;
            }
            $conn->execute('DROP TRIGGER IF EXISTS `' . $trigger . '`');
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
     * 临时把本用例的配置设为主配置（子进程按库里的主配置取存储器），结束时恢复原主配置。
     *
     * @param \Closure(): void $action
     */
    private function withMaster(int $configId, \Closure $action): void
    {
        $conn = self::conn();
        $masters = array_map(static fn(mixed $id): int => (int) $id, Db::table($conn, FileConfigRepository::TABLE)
            ->where('master', '=', 1)->where('deleted', '=', 0)->column('id'));
        Db::table($conn, FileConfigRepository::TABLE)->whereIn('id', $masters)->update(['master' => 0]);
        Db::table($conn, FileConfigRepository::TABLE)->where('id', '=', $configId)->update(['master' => 1]);
        try {
            $action();
        } finally {
            Db::table($conn, FileConfigRepository::TABLE)->where('id', '=', $configId)->update(['master' => 0]);
            Db::table($conn, FileConfigRepository::TABLE)->whereIn('id', $masters)->update(['master' => 1]);
        }
    }

    /** 本用例生成的名字（只含字母、数字、`-`、`_`、`.`、`/`）写成 SQL 字面量。 */
    private static function literal(string $text): string
    {
        self::assertMatchesRegularExpression('#^[\w./-]+$#', $text);

        return "'" . $text . "'";
    }

    /**
     * @return array{process: resource, stdout: resource, stderr: resource}
     */
    private static function startChild(string $directory, string $name, string $content): array
    {
        $process = proc_open(
            [PHP_BINARY, dirname(__DIR__, 2) . '/fixtures/infra/file/upload_child.php', $directory, $name, $content],
            [0 => ['pipe', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']],
            $pipes,
        );
        self::assertIsResource($process);
        fclose($pipes[0]);

        return ['process' => $process, 'stdout' => $pipes[1], 'stderr' => $pipes[2]];
    }

    /**
     * 等子进程结束，返回它输出的 JSON。
     *
     * @param array{process: resource, stdout: resource, stderr: resource} $child
     * @return array<string, mixed>
     */
    private static function finishChild(array $child): array
    {
        $out = (string) stream_get_contents($child['stdout']);
        $err = (string) stream_get_contents($child['stderr']);
        fclose($child['stdout']);
        fclose($child['stderr']);
        $code = proc_close($child['process']);
        self::assertSame(0, $code, '子进程退出码 ' . $code . '：' . $err);
        $result = json_decode($out, true);
        self::assertIsArray($result, '子进程输出：' . $out . $err);

        return $result;
    }

    /**
     * @param \Closure(): bool $ready
     * @param array{process: resource, stdout: resource, stderr: resource} $child
     */
    private static function waitUntil(\Closure $ready, array $child): void
    {
        $deadline = microtime(true) + 30;
        while (!$ready()) {
            self::assertTrue(proc_get_status($child['process'])['running'], '子进程提前结束');
            self::assertLessThan($deadline, microtime(true), '子进程 30 秒内没有停在登记前');
            usleep(50_000);
        }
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
        $id = Db::insert(self::conn(), FileRepository::TABLE, [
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
        $row = Db::table(self::conn(), FileRepository::TABLE)->where('id', '=', $id)->field(new Raw(self::deletedAsInt() . ' AS d, updater'))->find();
        self::assertIsArray($row);

        return array_map(static fn(mixed $v): ?string => $v === null ? null : (string) $v, $row);
    }

    /**
     * @return list<array<string, ?string>>
     */
    private function contentRows(int $configId, string $path): array
    {
        $sha = match (true) {
            self::isPostgres() => "encode(content, 'hex')",
            self::isSqlServer() => "LOWER(CONVERT(varchar(64), HASHBYTES('SHA2_256', content), 2))",
            default => 'SHA2(content, 256)',
        };
        $rows = Db::table(self::conn(), FileContentRepository::TABLE)->where('config_id', '=', $configId)->where('path', '=', $path)
            ->field(new Raw(self::deletedAsInt() . ' AS d, creator, updater, ' . $sha . ' AS sha'))->order('id')->select()->toArray();
        if (self::isPostgres()) {
            // openGauss 没有 sha256(bytea)，取回原文在这里算
            $rows = array_map(static fn(array $row): array => ['sha' => hash('sha256', (string) hex2bin((string) $row['sha']))] + $row, $rows);
        }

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
