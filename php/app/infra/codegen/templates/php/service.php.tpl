<?= "<?php\n" ?>

declare(strict_types=1);

namespace <?= $ctx->php->namespace ?>;

<?php $merge = $ctx->mergesSubs() && $ctx->subs !== [] ?>
<?php $erp = $ctx->isErp() && $ctx->subs !== [] ?>
use app\framework\common\exception\ServiceException;
<?php if ($ctx->subs): ?>
use app\framework\db\Transactions;
<?php endif ?>
use app\framework\tenant\TenantScope;
<?php if ($erp): ?>
use app\framework\web\PageParam;
<?php endif ?>
use think\db\ConnectionInterface;

/**
 * <?= $ctx->php->classComment ?> Service（<?= $ctx->php->name ?>ServiceImpl）。
<?php if ($merge): ?>
 *
 * 主子表：新增、修改、删除时在同一事务里写子表（MASTER_NORMAL、MASTER_INNER），子表按关联字段查询。
<?php elseif ($erp): ?>
 *
 * 主子表（ERP 模式）：删除主表时在同一事务里删除子表，子表单独分页与增删改。
<?php endif ?>
 */
final class <?= $ctx->php->name ?>Service
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly <?= $ctx->php->name ?>Repository $repository,
<?php foreach ($ctx->subs as $s): ?>
        private readonly <?= $s->php->name ?>Repository $<?= $s->php->var ?>Repository,
<?php endforeach ?>
    ) {}

    /**
     * 创建<?= $ctx->php->classComment ?>：请求里的编号非 null 时照写（BeanUtils.toBean），值为 null 的字段取列默认值。
     */
    public function create<?= $ctx->php->name ?>(TenantScope $tenant, ?int $operator, <?= $ctx->php->name ?>SaveReqVO $req): int
    {
<?php if ($merge): ?>
        return Transactions::run($this->conn, function (ConnectionInterface $conn) use ($tenant, $operator, $req): int {
            $id = $this->repository->insert($conn, $tenant, [
                <?= $ctx->php->pkColumnLiteral ?> => $req-><?= $ctx->php->pkProp ?>,
<?php foreach ($ctx->php->saveColumns as $c): ?>
                <?= $c->php->columnLiteral ?> => <?= $c->php->toRow ?>,
<?php endforeach ?>
            ], $operator);
<?php foreach ($ctx->subs as $s): ?>
<?php if ($s->many): ?>
            $this->create<?= $s->php->name ?>List($conn, $tenant, $operator, $id, $req-><?= $s->fieldProp ?>);
<?php else: ?>
            $this->create<?= $s->php->name ?>($conn, $tenant, $operator, $id, $req-><?= $s->fieldProp ?>);
<?php endif ?>
<?php endforeach ?>

            return $id;
        });
<?php else: ?>
<?php if ($ctx->isTree()): ?>
        $this->validateTree($tenant, null, $req);
<?php endif ?>
        return $this->repository->insert($this->conn, $tenant, [
            <?= $ctx->php->pkColumnLiteral ?> => $req-><?= $ctx->php->pkProp ?>,
<?php foreach ($ctx->php->saveColumns as $c): ?>
            <?= $c->php->columnLiteral ?> => <?= $c->php->toRow ?>,
<?php endforeach ?>
        ], $operator);
<?php endif ?>
    }

    /**
     * 更新<?= $ctx->php->classComment ?>：先校验存在，只写非 null 的字段（updateById）。
     */
    public function update<?= $ctx->php->name ?>(TenantScope $tenant, ?int $operator, <?= $ctx->php->name ?>SaveReqVO $req): void
    {
<?php if ($merge): ?>
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($tenant, $operator, $req): void {
            $id = $this->validate<?= $ctx->php->name ?>Exists($tenant, $req-><?= $ctx->php->pkProp ?>);
            $values = array_filter([
<?php foreach ($ctx->php->saveColumns as $c): ?>
                <?= $c->php->columnLiteral ?> => <?= $c->php->toRow ?>,
<?php endforeach ?>
            ], static fn(mixed $value): bool => $value !== null);
            $this->repository->updateById($conn, $tenant, $id, $values, $operator);
<?php foreach ($ctx->subs as $s): ?>
<?php if ($s->many): ?>
            $this->update<?= $s->php->name ?>List($conn, $tenant, $operator, $id, $req-><?= $s->fieldProp ?>);
<?php else: ?>
            $this->update<?= $s->php->name ?>($conn, $tenant, $operator, $id, $req-><?= $s->fieldProp ?>);
<?php endif ?>
<?php endforeach ?>
        });
<?php else: ?>
        $id = $this->validate<?= $ctx->php->name ?>Exists($tenant, $req-><?= $ctx->php->pkProp ?>);
<?php if ($ctx->isTree()): ?>
        $this->validateTree($tenant, $id, $req);
<?php endif ?>
        $values = array_filter([
<?php foreach ($ctx->php->saveColumns as $c): ?>
            <?= $c->php->columnLiteral ?> => <?= $c->php->toRow ?>,
<?php endforeach ?>
        ], static fn(mixed $value): bool => $value !== null);
        $this->repository->updateById($this->conn, $tenant, $id, $values, $operator);
<?php endif ?>
    }

    public function delete<?= $ctx->php->name ?>(TenantScope $tenant, ?int $operator, int $id): void
    {
<?php if ($ctx->subs): ?>
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($tenant, $operator, $id): void {
            $this->validate<?= $ctx->php->name ?>Exists($tenant, $id);
            $this->repository->deleteByIds($conn, $tenant, [$id], $operator);
<?php foreach ($ctx->subs as $s): ?>
            $this-><?= $s->php->var ?>Repository->deleteByJoins($conn, $tenant, [$id], $operator);
<?php endforeach ?>
        });
<?php else: ?>
        $this->validate<?= $ctx->php->name ?>Exists($tenant, $id);
<?php if ($ctx->isTree()): ?>
        if ($this->repository->hasChildren($this->conn, $tenant, $id)) {
            throw ServiceException::of(<?= $ctx->php->name ?>ErrorCode::hasChildren());
        }
<?php endif ?>
        $this->repository->deleteByIds($this->conn, $tenant, [$id], $operator);
<?php endif ?>
    }

<?php if (!$ctx->isTree()): ?>
    /**
     * 批量删除<?= $ctx->php->classComment ?>：不校验是否存在，空集合什么都不做。
     *
     * @param list<int> $ids
     */
    public function delete<?= $ctx->php->name ?>List(TenantScope $tenant, ?int $operator, array $ids): void
    {
<?php if ($ctx->subs): ?>
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($tenant, $operator, $ids): void {
            $this->repository->deleteByIds($conn, $tenant, $ids, $operator);
<?php foreach ($ctx->subs as $s): ?>
            $this-><?= $s->php->var ?>Repository->deleteByJoins($conn, $tenant, $ids, $operator);
<?php endforeach ?>
        });
<?php else: ?>
        $this->repository->deleteByIds($this->conn, $tenant, $ids, $operator);
<?php endif ?>
    }

<?php endif ?>
    public function get<?= $ctx->php->name ?>(TenantScope $tenant, int $id): ?<?= $ctx->php->name ?>DO
    {
        return $this->repository->selectById($this->conn, $tenant, $id);
    }

<?php if ($ctx->isTree()): ?>
    /** @return list<<?= $ctx->php->name ?>DO> */
    public function get<?= $ctx->php->name ?>List(TenantScope $tenant, <?= $ctx->php->name ?>ListReqVO $req): array
    {
        return $this->repository->selectList($this->conn, $tenant, $req);
    }

    private function validateTree(TenantScope $tenant, ?int $id, <?= $ctx->php->name ?>SaveReqVO $req): void
    {
        $parentId = $req-><?= $ctx->treeParentColumn->php->prop ?>;
        if ($parentId !== null && $parentId !== 0) {
            if ($parentId === $id) {
                throw ServiceException::of(<?= $ctx->php->name ?>ErrorCode::parentError());
            }
            $parent = $this->get<?= $ctx->php->name ?>($tenant, $parentId)
                ?? throw ServiceException::of(<?= $ctx->php->name ?>ErrorCode::parentNotExists());
            for ($i = 0; $id !== null && $i < 32767; $i++) {
                $parentId = $parent-><?= $ctx->treeParentColumn->php->prop ?>;
                if ($parentId === $id) {
                    throw ServiceException::of(<?= $ctx->php->name ?>ErrorCode::parentIsChild());
                }
                if ($parentId === null || $parentId === 0) {
                    break;
                }
                $parent = $this->get<?= $ctx->php->name ?>($tenant, $parentId);
                if ($parent === null) {
                    break;
                }
            }
        }
        $sibling = $this->repository->selectByParentAndName($this->conn, $tenant, $req);
        if ($sibling !== null && $sibling-><?= $ctx->php->pkProp ?> !== $id) {
            throw ServiceException::of(<?= $ctx->php->name ?>ErrorCode::nameDuplicate());
        }
    }

<?php else: ?>
    /**
     * @return array{0: int, 1: list<<?= $ctx->php->name ?>DO>}
     */
    public function get<?= $ctx->php->name ?>Page(TenantScope $tenant, <?= $ctx->php->name ?>PageReqVO $req): array
    {
        return $this->repository->selectPage($this->conn, $tenant, $req);
    }

<?php endif ?>
    private function validate<?= $ctx->php->name ?>Exists(TenantScope $tenant, ?int $id): int
    {
        if ($id === null || $this->repository->selectById($this->conn, $tenant, $id) === null) {
            throw ServiceException::of(<?= $ctx->php->name ?>ErrorCode::<?= $ctx->php->errorMethod ?>());
        }

        return $id;
    }
<?php foreach ($ctx->subs as $s): ?>
<?php $repo = '$this->' . $s->php->var . 'Repository' ?>
<?php $idGiven = $s->php->joinColumnLiteral === $s->php->pkColumnLiteral ? '' : '$id !== null && ' ?>

    // ==================== 子表（<?= $s->php->classComment ?>） ====================
<?php if ($erp): ?>

    /**
     * @return array{0: int, 1: list<<?= $s->php->name ?>DO>}
     */
    public function get<?= $s->php->name ?>Page(TenantScope $tenant, PageParam $page, <?= $s->php->joinType ?> $joinValue): array
    {
        return <?= $repo ?>->selectPageByJoin($this->conn, $tenant, $page, $joinValue);
    }

    /**
     * 创建<?= $s->php->classComment ?>（Java 的 clean() 清掉创建、更新时间等，由 Repository 填写）。
<?php if (!$s->many): ?>
     * 一对一：主表下已有一条时报「已存在」。
<?php endif ?>
     */
    public function create<?= $s->php->name ?>(TenantScope $tenant, ?int $operator, <?= $s->php->name ?>SaveReqVO $req): int
    {
<?php if (!$s->many): ?>
        $row = $req->toRow();
        $joinValue = $row[<?= $s->php->joinColumnLiteral ?>] ?? null;
        if ($joinValue !== null && <?= $repo ?>->selectByJoin($this->conn, $tenant, $joinValue) !== null) {
            throw ServiceException::of(<?= $ctx->php->name ?>ErrorCode::<?= $s->php->existsMethod ?>());
        }

        return <?= $repo ?>->insert($this->conn, $tenant, self::withoutNulls($row), $operator);
<?php else: ?>
        return <?= $repo ?>->insert($this->conn, $tenant, self::withoutNulls($req->toRow()), $operator);
<?php endif ?>
    }

    /**
     * 更新<?= $s->php->classComment ?>：先校验存在，只写非 null 的字段。
     */
    public function update<?= $s->php->name ?>(TenantScope $tenant, ?int $operator, <?= $s->php->name ?>SaveReqVO $req): void
    {
        $id = $req-><?= $s->php->pkProp ?>;
        if ($id === null || <?= $repo ?>->selectById($this->conn, $tenant, $id) === null) {
            throw ServiceException::of(<?= $ctx->php->name ?>ErrorCode::<?= $s->php->errorMethod ?>());
        }
        $row = self::withoutNulls($req->toRow());
        unset($row[<?= $s->php->pkColumnLiteral ?>]);
        <?= $repo ?>->updateById($this->conn, $tenant, $id, $row, $operator);
    }

    /**
     * 删除<?= $s->php->classComment ?>：不校验是否存在（deleteById）。
     */
    public function delete<?= $s->php->name ?>(TenantScope $tenant, ?int $operator, int $id): void
    {
        <?= $repo ?>->deleteByIds($this->conn, $tenant, [$id], $operator);
    }

    /**
     * @param list<int> $ids
     */
    public function delete<?= $s->php->name ?>List(TenantScope $tenant, ?int $operator, array $ids): void
    {
        <?= $repo ?>->deleteByIds($this->conn, $tenant, $ids, $operator);
    }

    public function get<?= $s->php->name ?>(TenantScope $tenant, int $id): ?<?= $s->php->name ?>DO
    {
        return <?= $repo ?>->selectById($this->conn, $tenant, $id);
    }
<?php elseif ($s->many): ?>

    /**
     * @return list<<?= $s->php->name ?>DO>
     */
    public function get<?= $s->php->name ?>ListBy<?= $s->joinName ?>(TenantScope $tenant, <?= $s->php->joinType ?> $joinValue): array
    {
        return <?= $repo ?>->selectListByJoin($this->conn, $tenant, $joinValue);
    }

    /**
     * 新增主表时插入子表：空列表（或 null）什么都不做，每一条的关联字段设为主表编号。成员为 null 时 Java 空指针，按系统异常。
     *
     * @param list<<?= $s->php->name ?>SaveReqVO|null>|null $list
     */
    private function create<?= $s->php->name ?>List(ConnectionInterface $conn, TenantScope $tenant, ?int $operator, int $masterId, ?array $list): void
    {
        foreach ($list ?? [] as $item) {
            $row = ($item ?? throw new \RuntimeException(<?= $s->fieldLiteral ?> . ' 里有 null 成员'))->toRow();
            $row[<?= $s->php->joinColumnLiteral ?>] = $masterId;
            <?= $repo ?>->insert($conn, $tenant, self::withoutNulls($row), $operator);
        }
    }

    /**
     * 修改主表时按编号对比子表（diffList）：编号相同的更新，新的插入，不在请求里的删除。列表或成员为 null 时
     * Java 空指针，按系统异常。
     *
     * @param list<<?= $s->php->name ?>SaveReqVO|null>|null $list
     */
    private function update<?= $s->php->name ?>List(ConnectionInterface $conn, TenantScope $tenant, ?int $operator, int $masterId, ?array $list): void
    {
        if ($list === null) {
            throw new \RuntimeException(<?= $s->fieldLiteral ?> . ' 为 null');
        }
        $old = [];
        foreach (<?= $repo ?>->selectListByJoin($conn, $tenant, $masterId) as $row) {
            $old[$row-><?= $s->php->pkProp ?>] = true;
        }
        $kept = [];
        foreach ($list as $item) {
            $row = ($item ?? throw new \RuntimeException(<?= $s->fieldLiteral ?> . ' 里有 null 成员'))->toRow();
            $row[<?= $s->php->joinColumnLiteral ?>] = $masterId;
            $id = $row[<?= $s->php->pkColumnLiteral ?>];
            if (<?= $idGiven ?>isset($old[$id])) {
                $kept[$id] = true;
                unset($row[<?= $s->php->pkColumnLiteral ?>]);
                <?= $repo ?>->updateById($conn, $tenant, $id, self::withoutNulls($row), $operator);
            } else {
                <?= $repo ?>->insert($conn, $tenant, self::withoutNulls($row), $operator);
            }
        }
        <?= $repo ?>->deleteByIds($conn, $tenant, array_keys(array_diff_key($old, $kept)), $operator);
    }
<?php else: ?>

    public function get<?= $s->php->name ?>By<?= $s->joinName ?>(TenantScope $tenant, <?= $s->php->joinType ?> $joinValue): ?<?= $s->php->name ?>DO
    {
        return <?= $repo ?>->selectByJoin($this->conn, $tenant, $joinValue);
    }

    /**
     * 新增主表时插入子表：为 null 时什么都不做，关联字段设为主表编号。
     */
    private function create<?= $s->php->name ?>(ConnectionInterface $conn, TenantScope $tenant, ?int $operator, int $masterId, ?<?= $s->php->name ?>SaveReqVO $item): void
    {
        if ($item === null) {
            return;
        }
        $row = $item->toRow();
        $row[<?= $s->php->joinColumnLiteral ?>] = $masterId;
        <?= $repo ?>->insert($conn, $tenant, self::withoutNulls($row), $operator);
    }

    /**
     * 修改主表时写子表（insertOrUpdate）：为 null 时什么都不做；编号为 null 或不存在时插入，否则更新。
     */
    private function update<?= $s->php->name ?>(ConnectionInterface $conn, TenantScope $tenant, ?int $operator, int $masterId, ?<?= $s->php->name ?>SaveReqVO $item): void
    {
        if ($item === null) {
            return;
        }
        $row = $item->toRow();
        $row[<?= $s->php->joinColumnLiteral ?>] = $masterId;
        $id = $row[<?= $s->php->pkColumnLiteral ?>];
        if (<?= $idGiven ?><?= $repo ?>->selectById($conn, $tenant, $id) !== null) {
            unset($row[<?= $s->php->pkColumnLiteral ?>]);
            <?= $repo ?>->updateById($conn, $tenant, $id, self::withoutNulls($row), $operator);

            return;
        }
        <?= $repo ?>->insert($conn, $tenant, self::withoutNulls($row), $operator);
    }
<?php endif ?>
<?php endforeach ?>
<?php if ($ctx->subs): ?>

    /**
     * MyBatis Plus 按 DO 写入时跳过值为 null 的字段。
     *
     * @param array<string, mixed> $row
     * @return array<string, mixed>
     */
    private static function withoutNulls(array $row): array
    {
        return array_filter($row, static fn(mixed $value): bool => $value !== null);
    }
<?php endif ?>
}
