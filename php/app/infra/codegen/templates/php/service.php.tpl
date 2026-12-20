<?= "<?php\n" ?>

declare(strict_types=1);

namespace <?= $ctx->php->namespace ?>;

use app\framework\common\exception\ServiceException;
<?php if ($ctx->php->saveHasTime): ?>
use app\framework\db\Db;
<?php endif ?>
use app\framework\tenant\TenantScope;
use think\db\ConnectionInterface;

/**
 * <?= $ctx->php->classComment ?> Service（<?= $ctx->php->name ?>ServiceImpl）。
 */
final class <?= $ctx->php->name ?>Service
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly <?= $ctx->php->name ?>Repository $repository,
    ) {}

    /**
     * 创建<?= $ctx->php->classComment ?>：请求里的编号非 null 时照写（BeanUtils.toBean），值为 null 的字段取列默认值。
     */
    public function create<?= $ctx->php->name ?>(TenantScope $tenant, ?int $operator, <?= $ctx->php->name ?>SaveReqVO $req): int
    {
        return $this->repository->insert($this->conn, $tenant, [
            <?= $ctx->php->pkColumnLiteral ?> => $req-><?= $ctx->php->pkProp ?>,
<?php foreach ($ctx->php->saveColumns as $c): ?>
            <?= $c->php->columnLiteral ?> => <?= $c->php->toRow ?>,
<?php endforeach ?>
        ], $operator);
    }

    /**
     * 更新<?= $ctx->php->classComment ?>：先校验存在，只写非 null 的字段（updateById）。
     */
    public function update<?= $ctx->php->name ?>(TenantScope $tenant, ?int $operator, <?= $ctx->php->name ?>SaveReqVO $req): void
    {
        $id = $this->validate<?= $ctx->php->name ?>Exists($tenant, $req-><?= $ctx->php->pkProp ?>);
        $values = array_filter([
<?php foreach ($ctx->php->saveColumns as $c): ?>
            <?= $c->php->columnLiteral ?> => <?= $c->php->toRow ?>,
<?php endforeach ?>
        ], static fn(mixed $value): bool => $value !== null);
        $this->repository->updateById($this->conn, $tenant, $id, $values, $operator);
    }

    public function delete<?= $ctx->php->name ?>(TenantScope $tenant, ?int $operator, int $id): void
    {
        $this->validate<?= $ctx->php->name ?>Exists($tenant, $id);
        $this->repository->deleteByIds($this->conn, $tenant, [$id], $operator);
    }

    /**
     * 批量删除<?= $ctx->php->classComment ?>：不校验是否存在，空集合什么都不做。
     *
     * @param list<int> $ids
     */
    public function delete<?= $ctx->php->name ?>List(TenantScope $tenant, ?int $operator, array $ids): void
    {
        $this->repository->deleteByIds($this->conn, $tenant, $ids, $operator);
    }

    public function get<?= $ctx->php->name ?>(TenantScope $tenant, int $id): ?<?= $ctx->php->name ?>DO
    {
        return $this->repository->selectById($this->conn, $tenant, $id);
    }

    /**
     * @return array{0: int, 1: list<<?= $ctx->php->name ?>DO>}
     */
    public function get<?= $ctx->php->name ?>Page(TenantScope $tenant, <?= $ctx->php->name ?>PageReqVO $req): array
    {
        return $this->repository->selectPage($this->conn, $tenant, $req);
    }

    private function validate<?= $ctx->php->name ?>Exists(TenantScope $tenant, ?int $id): int
    {
        if ($id === null || $this->repository->selectById($this->conn, $tenant, $id) === null) {
            throw ServiceException::of(<?= $ctx->php->name ?>ErrorCode::<?= $ctx->php->errorMethod ?>());
        }

        return $id;
    }
}
