<?php

declare(strict_types=1);

namespace app\system\dict;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\LongList;
use app\framework\web\PageParam;
use app\system\enums\ErrorCode;
use think\db\ConnectionInterface;

/**
 * 字典类型（Java DictTypeServiceImpl）。
 */
final class DictTypeService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly DictRepository $repository,
        private readonly YudaoConfig $config,
    ) {}

    /**
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<DictTypeDO>}
     */
    public function getDictTypePage(PageParam $page, ?string $name, ?string $type, ?int $status, array $createTime): array
    {
        return $this->repository->selectTypePage($this->conn, $page, $name, $type, $status, $createTime);
    }

    public function getDictType(int $id): ?DictTypeDO
    {
        return $this->repository->selectTypeById($this->conn, $id);
    }

    public function getDictTypeByType(string $type): ?DictTypeDO
    {
        return $this->repository->selectTypeByType($this->conn, $type);
    }

    /**
     * 全部字典类型（不看状态）。
     *
     * @return list<DictTypeDO>
     */
    public function getDictTypeList(): array
    {
        return $this->repository->selectTypeList($this->conn);
    }

    /**
     * DictTypeServiceImpl#createDictType：deleted_time 写 LocalDateTimeUtils.EMPTY（1970-01-01 00:00:00，唯一索引含
     * deleted_time）。
     */
    public function createDictType(?int $operator, DictTypeSaveReqVO $req): int
    {
        $this->validateDictTypeNameUnique(null, $req->name);
        $this->validateDictTypeUnique(null, $req->type);

        return $this->repository->insertType($this->conn, [
            'id' => $req->id,
            'name' => $req->name,
            'type' => $req->type,
            'status' => $req->status,
            'remark' => $req->remark,
            'deleted_time' => '1970-01-01 00:00:00',
        ], $operator);
    }

    public function updateDictType(?int $operator, DictTypeSaveReqVO $req): void
    {
        if ($req->id !== null && $this->getDictType($req->id) === null) {
            throw ServiceException::of(ErrorCode::dictTypeNotExists());
        }
        $this->validateDictTypeNameUnique($req->id, $req->name);
        $this->validateDictTypeUnique($req->id, $req->type);
        if ($req->id === null) {
            return;
        }
        $values = ['name' => $req->name, 'type' => $req->type, 'status' => $req->status];
        if ($req->remark !== null) {
            $values['remark'] = $req->remark;
        }
        $this->repository->updateTypeById($this->conn, $req->id, $values, $operator);
    }

    public function deleteDictType(int $id): void
    {
        $type = $this->getDictType($id);
        if ($type === null) {
            throw ServiceException::of(ErrorCode::dictTypeNotExists());
        }
        if ($this->repository->selectDataCountByDictType($this->conn, $type->type) > 0) {
            throw ServiceException::of(ErrorCode::dictTypeHasChildren());
        }
        $this->repository->updateTypeToDelete($this->conn, $id, $this->config->now());
    }

    /**
     * DictTypeServiceImpl#deleteDictTypeList：先 selectByIds（空集合时 MyBatis 报错，按系统异常），存在的类型有字典数据
     * 时拒绝；之后对每个编号执行原生删除。没有任何成员（`ids=`）才报系统异常，只有 null 成员（`ids=,`）时成功。
     */
    public function deleteDictTypeList(LongList $list): void
    {
        if ($list->values === [] && !$list->hasNull()) {
            throw new \RuntimeException('selectByIds 的编号集合为空（MyBatis 拼出 IN ()）');
        }
        // null 成员：selectByIds 的 IN (..., null) 与 updateToDelete 的 id = null 都匹配不到行
        $ids = $list->values;
        if ($ids === []) {
            return;
        }
        foreach ($this->repository->selectTypesByIds($this->conn, $ids) as $type) {
            if ($this->repository->selectDataCountByDictType($this->conn, $type->type) > 0) {
                throw ServiceException::of(ErrorCode::dictTypeHasChildren());
            }
        }
        $now = $this->config->now();
        foreach ($ids as $id) {
            $this->repository->updateTypeToDelete($this->conn, $id, $now);
        }
    }

    private function validateDictTypeNameUnique(?int $id, string $name): void
    {
        $found = $this->repository->selectTypeByName($this->conn, $name);
        if ($found !== null && ($id === null || $found->id !== $id)) {
            throw ServiceException::of(ErrorCode::dictTypeNameDuplicate());
        }
    }

    private function validateDictTypeUnique(?int $id, string $type): void
    {
        if ($type === '') {
            return;
        }
        $found = $this->repository->selectTypeByType($this->conn, $type);
        if ($found !== null && ($id === null || $found->id !== $id)) {
            throw ServiceException::of(ErrorCode::dictTypeTypeDuplicate());
        }
    }
}
