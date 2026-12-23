<?php

declare(strict_types=1);

namespace app\infra\file;

use app\framework\common\exception\ServiceException;
use app\framework\db\Transactions;
use app\framework\web\binding\LongList;
use app\framework\web\PageParam;
use app\infra\enums\ErrorCode;
use app\infra\enums\FileStorage;
use app\infra\file\client\DbFileClient;
use app\infra\file\client\FileClient;
use app\infra\file\client\FileClientConfig;
use app\infra\file\client\FtpFileClient;
use app\infra\file\client\LoadedFileClients;
use app\infra\file\client\LocalFileClient;
use app\infra\file\client\S3FileClient;
use app\infra\file\client\SftpFileClient;
use think\db\ConnectionInterface;

/**
 * 文件配置（Java FileConfigServiceImpl）。
 *
 * 与 Java 的差异（同 Go，php/AGENTS.md 第 13 节）：
 * - Java 用 Guava 本地缓存（10 秒刷新）保存各配置的客户端；这里每次按库里的配置构造，不缓存。配置删除后，本实例
 *   构造过的仍可用（LoadedFileClients）；修改后没再用过就删除的不可用，Java 会沿用修改前的客户端。
 * - 切换主配置、删除、批量删除在 READ COMMITTED 事务里先按编号顺序锁住全部未删除的配置行，再在锁内判断目标是否存在、
 *   是否主配置，三者彼此串行，始终恰好留一条主配置。Java 在事务外判断：切换时目标被并发删除会让所有配置都不是主配置，
 *   删除时目标被并发设为主配置会删掉主配置。校验的顺序与错误码不变。
 */
final class FileConfigService
{
    /**
     * FileConfigServiceImpl#testFileConfig 上传的测试图片（Java resources `file/erweima.jpg`）。
     */
    private const string TEST_IMAGE = __DIR__ . '/assets/erweima.jpg';

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly FileConfigRepository $repository,
        private readonly FileContentRepository $contents,
        private readonly LoadedFileClients $loaded,
    ) {}

    /**
     * FileConfigServiceImpl#createFileConfig：config 按 storage 的配置类解析并校验，新建的不是主配置。
     */
    public function createFileConfig(?int $operator, FileConfigSaveReqVO $req): int
    {
        $config = FileClientConfig::fromRequest($req->storage, $req->config);

        return $this->repository->insert($this->conn, [
            'id' => $req->id,
            'name' => $req->name,
            'storage' => $req->storage,
            'remark' => $req->remark,
            'master' => 0,
            'config' => $config->toJson(),
        ], $operator);
    }

    /**
     * FileConfigServiceImpl#updateFileConfig：config 按库里原有的 storage 解析，但请求里的 storage 照样写入（与 Java
     * 一致）；master 不改，remark 为 null 时不写。
     */
    public function updateFileConfig(?int $operator, FileConfigSaveReqVO $req): void
    {
        $found = $this->validateFileConfigExists($req->id);
        $config = FileClientConfig::fromRequest($found->storage, $req->config);
        $values = ['name' => $req->name, 'storage' => $req->storage, 'config' => $config->toJson()];
        if ($req->remark !== null) {
            $values['remark'] = $req->remark;
        }
        $this->repository->updateById($this->conn, $found->id, $values, $operator);
        $this->loaded->forget($found->id);
    }

    /**
     * FileConfigServiceImpl#updateFileConfigMaster（事务）：先把所有未删除的配置置为非主配置，再把该配置置为主配置。
     */
    public function updateFileConfigMaster(?int $operator, int $id): void
    {
        $this->validateFileConfigExists($id);
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $id): void {
            if (!array_key_exists($id, $this->repository->lockAll($conn))) {
                throw ServiceException::of(ErrorCode::fileConfigNotExists());
            }
            $this->repository->updateAll($conn, ['master' => 0], $operator);
            $this->repository->updateById($conn, $id, ['master' => 1], $operator);
        }, Transactions::READ_COMMITTED);
    }

    /**
     * FileConfigServiceImpl#deleteFileConfig：主配置不允许删除。
     */
    public function deleteFileConfig(?int $operator, int $id): void
    {
        $this->validateFileConfigExists($id);
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $id): void {
            $locked = $this->repository->lockAll($conn);
            if (!array_key_exists($id, $locked)) {
                throw ServiceException::of(ErrorCode::fileConfigNotExists());
            }
            if ($locked[$id]) {
                throw ServiceException::of(ErrorCode::fileConfigDeleteFailMaster());
            }
            $this->repository->deleteByIds($conn, [$id], $operator);
        }, Transactions::READ_COMMITTED);
    }

    /**
     * FileConfigServiceImpl#deleteFileConfigList：先 selectByIds（空集合时 MyBatis 报错，按系统异常；读出的每一行都解析
     * config），任一为主配置时整体拒绝；不存在的编号忽略；null 成员匹配不到行（`ids=,` 成功）。
     *
     * 判定与删除只针对同一事务里已锁住的现存行（lockedTargets）：锁之后其它事务才提交的新行（例如按请求里的编号显式
     * 创建的配置）不在锁集合里，既不参与主配置判定，也不会被这次批删删掉。
     */
    public function deleteFileConfigList(?int $operator, LongList $ids): void
    {
        if ($ids->values === [] && !$ids->hasNull()) {
            throw new \RuntimeException('selectByIds 的编号集合为空（MyBatis 拼出 IN ()）');
        }
        if ($ids->values === []) {
            return;
        }
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $ids): void {
            $targets = self::lockedTargets($this->repository->lockAll($conn), $ids->values);
            if ($targets === []) {
                return;
            }
            foreach ($this->repository->selectByIds($conn, $targets) as $config) {
                if ($config->master) {
                    throw ServiceException::of(ErrorCode::fileConfigDeleteFailMaster());
                }
            }
            $this->repository->deleteByIds($conn, $targets, $operator);
        }, Transactions::READ_COMMITTED);
    }

    /**
     * 请求编号里已锁住的那些（去重，按请求顺序）。
     *
     * @param array<int, bool> $locked 编号 → 是否主配置（lockAll 的结果）
     * @param list<int> $ids
     * @return list<int>
     */
    public static function lockedTargets(array $locked, array $ids): array
    {
        return array_values(array_unique(array_filter($ids, static fn(int $id): bool => array_key_exists($id, $locked))));
    }

    public function getFileConfig(int $id): ?FileConfigDO
    {
        return $this->repository->selectById($this->conn, $id);
    }

    /**
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<FileConfigDO>}
     */
    public function getFileConfigPage(PageParam $page, ?string $name, ?int $storage, array $createTime): array
    {
        return $this->repository->selectPage($this->conn, $page, $name, $storage, $createTime);
    }

    /**
     * FileConfigServiceImpl#testFileConfig：校验存在后，用该配置把测试图片上传到 `public/{无连字符 UUID}.jpg`，返回 URL；
     * 不写 infra_file（DB 存储器写一行 infra_file_content）。
     */
    public function testFileConfig(?int $operator, int $id): string
    {
        $this->validateFileConfigExists($id);
        $content = file_get_contents(self::TEST_IMAGE);
        if ($content === false) {
            throw new \RuntimeException('读取测试图片失败');
        }

        return $this->getFileClient($id)->upload($content, 'public/' . bin2hex(random_bytes(16)) . '.jpg', 'image/jpeg', $operator);
    }

    /**
     * FileConfigServiceImpl#getFileClient：每次按库里的配置构造（Java 有 Guava 缓存，见类注释）。配置已删除时，本实例
     * 构造过的客户端仍可用；没有构造过的 Java 缓存加载得到 null（Guava InvalidCacheLoadException），按系统异常。
     */
    public function getFileClient(int $id): FileClient
    {
        $found = $this->getFileConfig($id) ?? $this->loadedDeletedConfig($id)
            ?? throw new \RuntimeException('文件配置 ' . $id . ' 不存在，无法取得客户端');

        return $this->clientOf($found);
    }

    private function loadedDeletedConfig(int $id): ?FileConfigDO
    {
        $deleted = $this->repository->selectDeletedById($this->conn, $id);

        return $deleted?->config !== null && $this->loaded->contains($id, $deleted->config) ? $deleted : null;
    }

    /**
     * FileConfigServiceImpl#getMasterFileClient：FileConfigMapper#selectByMaster 是 selectOne，没有主配置（缓存加载得到
     * null）或有多个主配置（TooManyResultsException）时按系统异常。
     */
    public function getMasterFileClient(): FileClient
    {
        $masters = $this->repository->selectMasters($this->conn);

        return match (count($masters)) {
            0 => throw new \RuntimeException('没有主文件配置'),
            1 => $this->clientOf($masters[0]),
            default => throw new \RuntimeException('有多个主文件配置'),
        };
    }

    /**
     * FileClientFactoryImpl#createOrUpdateFileClient：按库里的 storage 选客户端类，以 `@class` 解析出的配置构造。两者
     * 不一致、或配置为空白历史值（读成 null）时，hutool ReflectUtil.newInstance 找不到匹配的构造器，按系统异常。
     * 构造只解析配置、不访问网络（FTP、SFTP 每次操作才连接）。构造成功后记入 LoadedFileClients。
     */
    private function clientOf(FileConfigDO $found): FileClient
    {
        $config = $found->config;
        if ($config === null || $config->storage !== $found->storage) {
            throw new \RuntimeException('文件配置 ' . $found->id . ' 的存储器与配置类型不一致');
        }

        $client = match ($found->storage) {
            FileStorage::DB => new DbFileClient($found->id, $config->string('domain'), $this->contents, $this->conn),
            FileStorage::LOCAL => new LocalFileClient(
                $found->id,
                $config->string('basePath') ?? throw new \RuntimeException('文件配置 ' . $found->id . ' 没有 basePath'),
                $config->string('domain'),
            ),
            FileStorage::FTP => new FtpFileClient($found->id, $config),
            FileStorage::SFTP => new SftpFileClient($found->id, $config),
            FileStorage::S3 => new S3FileClient($found->id, $config),
            default => throw new \RuntimeException('未知的文件存储器 ' . $found->storage),
        };
        $this->loaded->add($found->id, $config);

        return $client;
    }

    /**
     * id 为 null 时 selectById(null) 查不到行，同样报不存在。
     */
    private function validateFileConfigExists(?int $id): FileConfigDO
    {
        $found = $id === null ? null : $this->getFileConfig($id);
        if ($found === null) {
            throw ServiceException::of(ErrorCode::fileConfigNotExists());
        }

        return $found;
    }
}
