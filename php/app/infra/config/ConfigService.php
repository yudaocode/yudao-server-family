<?php

declare(strict_types=1);

namespace app\infra\config;

use app\framework\common\exception\ServiceException;
use app\framework\web\binding\LongList;
use app\framework\web\PageParam;
use app\infra\enums\ConfigType;
use app\infra\enums\ErrorCode;
use think\db\ConnectionInterface;

/**
 * 参数配置（Java ConfigServiceImpl）。
 */
final class ConfigService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly ConfigRepository $repository,
    ) {}

    /**
     * ConfigServiceImpl#createConfig：新建的配置固定为自定义类型。
     */
    public function createConfig(?int $operator, ConfigSaveReqVO $req): int
    {
        $this->validateConfigKeyUnique(null, $req->key);

        return $this->repository->insert($this->conn, [
            'id' => $req->id,
            'category' => $req->category,
            'type' => ConfigType::CUSTOM,
            'name' => $req->name,
            'config_key' => $req->key,
            'value' => $req->value,
            'visible' => $req->visible ? 1 : 0,
            'remark' => $req->remark,
        ], $operator);
    }

    /**
     * ConfigServiceImpl#updateConfig：id 为 null 时跳过存在校验，updateById 也不更新任何行；类型不随请求修改，remark 为
     * null 时不写。
     */
    public function updateConfig(?int $operator, ConfigSaveReqVO $req): void
    {
        $this->validateConfigExists($req->id);
        $this->validateConfigKeyUnique($req->id, $req->key);
        if ($req->id === null) {
            return;
        }
        $values = [
            'category' => $req->category, 'name' => $req->name, 'config_key' => $req->key, 'value' => $req->value,
            'visible' => $req->visible ? 1 : 0,
        ];
        if ($req->remark !== null) {
            $values['remark'] = $req->remark;
        }
        $this->repository->updateById($this->conn, $req->id, $values, $operator);
    }

    /**
     * ConfigServiceImpl#deleteConfig：系统内置的配置不允许删除。
     */
    public function deleteConfig(?int $operator, int $id): void
    {
        $config = $this->validateConfigExists($id);
        if ($config?->type === ConfigType::SYSTEM) {
            throw ServiceException::of(ErrorCode::configCanNotDeleteSystemType());
        }
        $this->repository->deleteByIds($this->conn, [$id], $operator);
    }

    /**
     * ConfigServiceImpl#deleteConfigList：先 selectByIds（空集合时 MyBatis 报错，按系统异常），任一为系统内置时整体拒绝；
     * 不存在的编号忽略；null 成员按 `IN (..., null)` 匹配不到行（`ids=,` 成功），没有任何成员（`ids=`）才报系统异常。
     */
    public function deleteConfigList(?int $operator, LongList $ids): void
    {
        if ($ids->values === [] && !$ids->hasNull()) {
            throw new \RuntimeException('selectByIds 的编号集合为空（MyBatis 拼出 IN ()）');
        }
        if ($ids->values === []) {
            return;
        }
        foreach ($this->repository->selectByIds($this->conn, $ids->values) as $config) {
            if ($config->type === ConfigType::SYSTEM) {
                throw ServiceException::of(ErrorCode::configCanNotDeleteSystemType());
            }
        }
        $this->repository->deleteByIds($this->conn, $ids->values, $operator);
    }

    public function getConfig(int $id): ?ConfigDO
    {
        return $this->repository->selectById($this->conn, $id);
    }

    /**
     * ConfigMapper#selectByKey（MyBatis-Plus selectOne）：多于一行未删除的同 key 配置时按系统异常
     * （TooManyResultsException）。
     */
    public function getConfigByKey(string $key): ?ConfigDO
    {
        $rows = $this->repository->selectListByKey($this->conn, $key, 2);
        if (count($rows) > 1) {
            throw new \RuntimeException('有多个未删除的同 key 参数配置');
        }

        return $rows[0] ?? null;
    }

    /**
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<ConfigDO>}
     */
    public function getConfigPage(PageParam $page, ?string $name, ?string $key, ?int $type, array $createTime): array
    {
        return $this->repository->selectPage($this->conn, $page, $name, $key, $type, $createTime);
    }

    private function validateConfigExists(?int $id): ?ConfigDO
    {
        if ($id === null) {
            return null;
        }
        $config = $this->getConfig($id);
        if ($config === null) {
            throw ServiceException::of(ErrorCode::configNotExists());
        }

        return $config;
    }

    /**
     * 管理侧查重取第一行（同 Go）。
     */
    private function validateConfigKeyUnique(?int $id, string $key): void
    {
        // 同样走 selectByKey（selectOne）：库里已有多条同 key 时按系统异常，不写库（Java 9be291b8，共用 E2E test_duplicate_key_rows）
        $found = $this->getConfigByKey($key);
        if ($found !== null && ($id === null || $found->id !== $id)) {
            throw ServiceException::of(ErrorCode::configKeyDuplicate());
        }
    }
}
