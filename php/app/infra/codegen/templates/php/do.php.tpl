<?= "<?php\n" ?>

declare(strict_types=1);

namespace <?= $ctx->php->namespace ?>;

use app\framework\db\Db;
<?php if ($ctx->php->respHasDecimal): ?>
use app\framework\web\json\RawJson;
<?php endif ?>
<?php if ($ctx->php->modelHasDate): ?>
use app\framework\web\LocalDate;
<?php endif ?>

/**
 * <?= $ctx->php->classComment ?>（<?= $ctx->php->tableName ?>）的一行，由代码生成器生成：继承 BaseDO，按租户隔离。
 *
 * 接入：把 <?= $ctx->php->name ?>ErrorCode 的错误码移到本模块的 enums/ErrorCode 并补充编号；在 route/ 下所属模块的路由文件里调用
 * <?= $ctx->php->name ?>Routes::register()；在 deptrac.yaml 里登记本模块的目录。导出 Excel（/export-excel）没有生成。
 */
final readonly class <?= $ctx->php->name ?>DO
{
    public const string TABLE = <?= $ctx->php->tableLiteral ?>;

<?php if ($ctx->php->modelCollections): ?>
    /**
<?php foreach ($ctx->php->modelCollections as $c): ?>
     * @param list<mixed>|null $<?= $c->php->prop ?><?= "\n" ?>
<?php endforeach ?>
     */
<?php endif ?>
    public function __construct(
        public int $<?= $ctx->php->pkProp ?>,
<?php foreach ($ctx->php->modelColumns as $c): ?>
        public <?= $c->php->type ?> $<?= $c->php->prop ?>,<?= $c->php->lineComment ?><?= "\n" ?>
<?php endforeach ?>
        public int $tenantId,
        public ?string $creator,
        public ?\DateTimeImmutable $createTime,
        public ?string $updater,
        public ?\DateTimeImmutable $updateTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row[<?= $ctx->php->pkColumnLiteral ?>],
<?php foreach ($ctx->php->modelColumns as $c): ?>
            <?= $c->php->fromRow ?>,
<?php endforeach ?>
            (int) $row['tenant_id'],
            $row['creator'] === null ? null : (string) $row['creator'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
            $row['updater'] === null ? null : (string) $row['updater'],
            Db::parseTime($row['update_time'] === null ? null : (string) $row['update_time'], $zone),
        );
    }

    /**
     * <?= $ctx->php->name ?>RespVO。
     *
     * @return array<string, mixed>
     */
    public function toRespVO(): array
    {
        return [
<?php foreach ($ctx->php->respColumns as $c): ?>
            <?= $c->php->keyLiteral ?> => <?= $c->php->respValue ?>,
<?php endforeach ?>
        ];
    }
<?php if ($ctx->php->modelCollections): ?>

    /**
     * 多选字段：库里是 JSON 数组文本。
     *
     * @return list<mixed>|null
     */
    private static function decodeList(mixed $value): ?array
    {
        if ($value === null || $value === '') {
            return null;
        }
        $list = json_decode((string) $value, true, 512, JSON_THROW_ON_ERROR);

        return is_array($list) ? array_values($list) : null;
    }
<?php endif ?>
}
