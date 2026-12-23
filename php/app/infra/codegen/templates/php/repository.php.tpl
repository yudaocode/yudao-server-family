<?= "<?php\n" ?>

declare(strict_types=1);

namespace <?= $ctx->php->namespace ?>;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
<?php if ($ctx->master !== null && $ctx->master->isErp()): ?>
use app\framework\web\PageParam;
<?php endif ?>
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * <?= $ctx->php->tableName ?> 继承 BaseDO，按租户隔离（<?= $ctx->php->name ?>Mapper）。
<?php if ($ctx->master !== null): ?>
 *
 * <?= $ctx->master->php->classComment ?>的子表：另按关联主表的字段查询与删除。
<?php endif ?>
 */
final class <?= $ctx->php->name ?>Repository
{
    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn, TenantScope $tenant): BaseQuery
    {
        return Db::notDeleted($tenant->table($conn, <?= $ctx->php->name ?>DO::TABLE), <?= $ctx->php->name ?>DO::TABLE);
    }

    public function selectById(ConnectionInterface $conn, TenantScope $tenant, int $id): ?<?= $ctx->php->name ?>DO
    {
        $row = $this->query($conn, $tenant)->where(<?= $ctx->php->pkColumnLiteral ?>, '=', $id)->limit(1)->find();

        return $row === null ? null : <?= $ctx->php->name ?>DO::fromRow($row, $this->config->zone());
    }

<?php if ($ctx->isTree()): ?>
    /** @return list<<?= $ctx->php->name ?>DO> */
    public function selectList(ConnectionInterface $conn, TenantScope $tenant, <?= $ctx->php->name ?>ListReqVO $req): array
    {
        $query = $this->query($conn, $tenant);
<?php foreach ($ctx->php->pageColumns as $c): ?>
        <?= $c->php->condition ?><?= "\n" ?>
<?php endforeach ?>
        $rows = $query->order(<?= $ctx->php->pkColumnLiteral ?>, 'desc')->select()->toArray();
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): <?= $ctx->php->name ?>DO => <?= $ctx->php->name ?>DO::fromRow($row, $zone), $rows));
    }

    public function hasChildren(ConnectionInterface $conn, TenantScope $tenant, int $id): bool
    {
        return $this->query($conn, $tenant)->where(<?= $ctx->treeParentColumn->php->columnLiteral ?>, '=', $id)->count() > 0;
    }

    /** 同一父级下同名的一行（selectOne），查到多行时按系统异常。条件值为 null 时是 `= NULL`，不命中。 */
    public function selectByParentAndName(ConnectionInterface $conn, TenantScope $tenant, <?= $ctx->php->name ?>SaveReqVO $req): ?<?= $ctx->php->name ?>DO
    {
        if ($req-><?= $ctx->treeParentColumn->php->prop ?> === null || $req-><?= $ctx->treeNameColumn->php->prop ?> === null) {
            return null;
        }
        $query = $this->query($conn, $tenant)
            ->where(<?= $ctx->treeParentColumn->php->columnLiteral ?>, '=', $req-><?= $ctx->treeParentColumn->php->prop ?>)
            ->where(<?= $ctx->treeNameColumn->php->columnLiteral ?>, '=', $req-><?= $ctx->treeNameColumn->php->prop ?>);
        $row = Db::one($query->limit(2)->select()->toArray());

        return $row === null ? null : <?= $ctx->php->name ?>DO::fromRow($row, $this->config->zone());
    }

<?php elseif ($ctx->master === null): ?>
    /**
     * <?= $ctx->php->name ?>Mapper#selectPage：按编号倒序。
     *
     * @return array{0: int, 1: list<<?= $ctx->php->name ?>DO>}
     */
    public function selectPage(ConnectionInterface $conn, TenantScope $tenant, <?= $ctx->php->name ?>PageReqVO $req): array
    {
        [$total, $rows] = $req->page->paginate(function () use ($conn, $tenant<?php if ($ctx->php->pageColumns): ?>, $req<?php endif ?>): BaseQuery {
            $query = $this->query($conn, $tenant);
<?php foreach ($ctx->php->pageColumns as $c): ?>
            <?= $c->php->condition ?><?= "\n" ?>
<?php endforeach ?>

            return $query;
        }, [<?= $ctx->php->pkColumnLiteral ?> => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): <?= $ctx->php->name ?>DO => <?= $ctx->php->name ?>DO::fromRow($row, $zone), $rows)];
    }

<?php endif ?>
    /**
     * @param array<string, mixed> $row
     */
    public function insert(ConnectionInterface $conn, TenantScope $tenant, array $row, ?int $operator): int
    {
        $row['tenant_id'] = $tenant->insertId();

        return Db::insertRow($conn, <?= $ctx->php->name ?>DO::TABLE, $row, $operator, $this->config->now(), <?= $ctx->php->pkColumnLiteral ?>);
    }

    /**
     * @param array<string, mixed> $values
     */
    public function updateById(ConnectionInterface $conn, TenantScope $tenant, int $id, array $values, ?int $operator): int
    {
        return Db::updateRow($this->query($conn, $tenant)->where(<?= $ctx->php->pkColumnLiteral ?>, '=', $id), $values, $operator, $this->config->now());
    }

    /**
     * @param list<int> $ids
     */
    public function deleteByIds(ConnectionInterface $conn, TenantScope $tenant, array $ids, ?int $operator): int
    {
        if ($ids === []) {
            return 0;
        }

        return Db::markDeletedBy($this->query($conn, $tenant)->whereIn(<?= $ctx->php->pkColumnLiteral ?>, $ids), <?= $ctx->php->name ?>DO::TABLE, $operator, $this->config->now());
    }
<?php if ($ctx->master !== null): ?>
<?php if ($ctx->master->isErp()): ?>

    /**
     * <?= $ctx->php->name ?>Mapper#selectPage(PageParam, 关联字段)：按编号倒序。
     *
     * @return array{0: int, 1: list<<?= $ctx->php->name ?>DO>}
     */
    public function selectPageByJoin(ConnectionInterface $conn, TenantScope $tenant, PageParam $page, <?= $ctx->php->joinType ?> $joinValue): array
    {
        [$total, $rows] = $page->paginate(
            fn(): BaseQuery => $this->query($conn, $tenant)->where(<?= $ctx->php->joinColumnLiteral ?>, '=', $joinValue),
            [<?= $ctx->php->pkColumnLiteral ?> => 'desc'],
        );
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): <?= $ctx->php->name ?>DO => <?= $ctx->php->name ?>DO::fromRow($row, $zone), $rows)];
    }
<?php endif ?>

    /**
     * <?= $ctx->php->name ?>Mapper#selectListBy…：按关联字段查询，不排序（同 Java 的 selectList）。
     *
     * @return list<<?= $ctx->php->name ?>DO>
     */
    public function selectListByJoin(ConnectionInterface $conn, TenantScope $tenant, <?= $ctx->php->joinType ?> $joinValue): array
    {
        $zone = $this->config->zone();
        $rows = $this->query($conn, $tenant)->where(<?= $ctx->php->joinColumnLiteral ?>, '=', $joinValue)->select()->toArray();

        return array_values(array_map(static fn(array $row): <?= $ctx->php->name ?>DO => <?= $ctx->php->name ?>DO::fromRow($row, $zone), $rows));
    }

    /**
     * <?= $ctx->php->name ?>Mapper#selectBy…：MyBatis Plus 的 selectOne 查到多条时报错，按系统异常。
     */
    public function selectByJoin(ConnectionInterface $conn, TenantScope $tenant, <?= $ctx->php->joinType ?> $joinValue): ?<?= $ctx->php->name ?>DO
    {
        $rows = $this->query($conn, $tenant)->where(<?= $ctx->php->joinColumnLiteral ?>, '=', $joinValue)->limit(2)->select()->toArray();
        if (count($rows) > 1) {
            throw new \RuntimeException('One record is expected, but the query result is multiple records');
        }

        return $rows === [] ? null : <?= $ctx->php->name ?>DO::fromRow($rows[0], $this->config->zone());
    }

    /**
     * <?= $ctx->php->name ?>Mapper#deleteBy…s：按关联字段批量删除，空集合什么都不做。
     *
     * @param list<int> $joinValues 主表编号
     */
    public function deleteByJoins(ConnectionInterface $conn, TenantScope $tenant, array $joinValues, ?int $operator): int
    {
        if ($joinValues === []) {
            return 0;
        }

        return Db::markDeletedBy($this->query($conn, $tenant)->whereIn(<?= $ctx->php->joinColumnLiteral ?>, $joinValues), <?= $ctx->php->name ?>DO::TABLE, $operator, $this->config->now());
    }
<?php endif ?>
}
