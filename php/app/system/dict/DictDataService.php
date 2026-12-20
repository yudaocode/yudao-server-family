<?php

declare(strict_types=1);

namespace app\system\dict;

use app\framework\common\enums\CommonStatus;
use app\framework\common\exception\ServiceException;
use app\framework\web\PageParam;
use app\system\enums\ErrorCode;
use think\db\ConnectionInterface;

/**
 * 字典数据（Java DictDataServiceImpl）。
 *
 * 与 Java 的差异：Java 的 DictFrameworkUtils 把字典数据在本进程缓存 1 分钟（@InDict 校验、字典标签解析用），这里
 * 每次查库，字典变更立即生效（同 Go）。
 */
final class DictDataService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly DictRepository $repository,
    ) {}

    /**
     * DictDataServiceImpl#getDictDataList(status, dictType)：按字典类型、sort 排序（稳定）。
     *
     * @return list<DictDataDO>
     */
    public function getDictDataList(?int $status, ?string $dictType): array
    {
        $rows = $this->repository->selectDataList($this->conn, $status, $dictType);
        // 字符串按字节比较，避免 PHP 把数字串按数值比较
        usort($rows, static fn(DictDataDO $a, DictDataDO $b): int => strcmp($a->dictType, $b->dictType) ?: $a->sort <=> $b->sort);

        return $rows;
    }

    /**
     * DictDataServiceImpl#getDictDataListByDictType：该类型全部状态的数据，按 sort 排序。
     *
     * @return list<DictDataDO>
     */
    public function getDictDataListByDictType(ConnectionInterface $conn, string $dictType): array
    {
        $rows = $this->repository->selectDataList($conn, null, $dictType);
        usort($rows, static fn(DictDataDO $a, DictDataDO $b): int => $a->sort <=> $b->sort);

        return $rows;
    }

    /**
     * DictFrameworkUtils#parseDictDataLabel：按值精确匹配该类型（全部状态）的字典数据，返回标签；找不到时返回 null。
     * conn 传调用方正在用的连接（事务里传事务连接）。
     */
    public function parseDictDataLabel(ConnectionInterface $conn, string $dictType, string $value): ?string
    {
        foreach ($this->getDictDataListByDictType($conn, $dictType) as $row) {
            if ($row->value === $value) {
                return $row->label;
            }
        }

        return null;
    }

    /**
     * @return array{0: int, 1: list<DictDataDO>}
     */
    public function getDictDataPage(PageParam $page, ?string $label, ?string $dictType, ?int $status): array
    {
        return $this->repository->selectDataPage($this->conn, $page, $label, $dictType, $status);
    }

    public function getDictData(int $id): ?DictDataDO
    {
        return $this->repository->selectDataById($this->conn, $id);
    }

    public function createDictData(?int $operator, DictDataSaveReqVO $req): int
    {
        $this->validateDictTypeExists($req->dictType);
        $this->validateDictDataValueUnique(null, $req->dictType, $req->value);

        return $this->repository->insertData($this->conn, [
            'id' => $req->id,
            'sort' => $req->sort,
            'label' => $req->label,
            'value' => $req->value,
            'dict_type' => $req->dictType,
            'status' => $req->status,
            'color_type' => $req->colorType,
            'css_class' => $req->cssClass,
            'remark' => $req->remark,
        ], $operator);
    }

    /**
     * DictDataServiceImpl#updateDictData：css_class 是 FieldStrategy.ALWAYS，为 null 时也写入。
     */
    public function updateDictData(?int $operator, DictDataSaveReqVO $req): void
    {
        if ($req->id !== null && $this->getDictData($req->id) === null) {
            throw ServiceException::of(ErrorCode::dictDataNotExists());
        }
        $this->validateDictTypeExists($req->dictType);
        $this->validateDictDataValueUnique($req->id, $req->dictType, $req->value);
        if ($req->id === null) {
            return;
        }
        $values = [
            'sort' => $req->sort, 'label' => $req->label, 'value' => $req->value, 'dict_type' => $req->dictType,
            'status' => $req->status, 'css_class' => $req->cssClass,
        ];
        if ($req->colorType !== null) {
            $values['color_type'] = $req->colorType;
        }
        if ($req->remark !== null) {
            $values['remark'] = $req->remark;
        }
        $this->repository->updateDataById($this->conn, $req->id, $values, $operator);
    }

    public function deleteDictData(?int $operator, int $id): void
    {
        if ($this->getDictData($id) === null) {
            throw ServiceException::of(ErrorCode::dictDataNotExists());
        }
        $this->repository->deleteDataByIds($this->conn, [$id], $operator);
    }

    /**
     * DictDataServiceImpl#deleteDictDataList：不校验是否存在；null 成员匹配不到行。
     *
     * @param list<int> $ids
     */
    public function deleteDictDataList(?int $operator, array $ids): void
    {
        $this->repository->deleteDataByIds($this->conn, $ids, $operator);
    }

    /**
     * `@InDict(type)` 校验：值为 null 时通过；与该类型任一字典值忽略大小写相等时通过；否则「请求参数不正确:必须在指定
     * 范围 [v1, v2]」（message 可覆盖默认文案，其中的 {value} 换成值列表）。
     */
    public function validateInDict(string $dictType, int|string|null $value, string $message = '必须在指定范围 {value}'): void
    {
        if ($value === null) {
            return;
        }
        $values = [];
        foreach ($this->getDictDataListByDictType($this->conn, $dictType) as $row) {
            if (strcasecmp($row->value, (string) $value) === 0) {
                return;
            }
            $values[] = $row->value;
        }

        throw ServiceException::invalidParam(str_replace('{value}', '[' . implode(', ', $values) . ']', $message));
    }

    private function validateDictDataValueUnique(?int $id, string $dictType, string $value): void
    {
        $found = $this->repository->selectDataByDictTypeAndValue($this->conn, $dictType, $value);
        if ($found !== null && ($id === null || $found->id !== $id)) {
            throw ServiceException::of(ErrorCode::dictDataValueDuplicate());
        }
    }

    private function validateDictTypeExists(string $dictType): void
    {
        $type = $this->repository->selectTypeByType($this->conn, $dictType);
        if ($type === null) {
            throw ServiceException::of(ErrorCode::dictTypeNotExists());
        }
        if ($type->status !== CommonStatus::ENABLE) {
            throw ServiceException::of(ErrorCode::dictTypeNotEnable());
        }
    }
}
