<?= "<?php\n" ?>

declare(strict_types=1);

namespace <?= $ctx->php->namespace ?>;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * <?= $ctx->php->tableName ?> 继承 BaseDO，按租户隔离（<?= $ctx->php->name ?>Mapper）。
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

    /**
     * @param array<string, mixed> $row
     */
    public function insert(ConnectionInterface $conn, TenantScope $tenant, array $row, ?int $operator): int
    {
        $row['tenant_id'] = $tenant->insertId();

        return Db::insertRow($conn, <?= $ctx->php->name ?>DO::TABLE, $row, $operator, $this->config->now());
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
}
