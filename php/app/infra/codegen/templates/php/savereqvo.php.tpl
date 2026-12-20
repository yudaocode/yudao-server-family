<?= "<?php\n" ?>

declare(strict_types=1);

namespace <?= $ctx->php->namespace ?>;

<?php $subFields = $ctx->mergesSubs() ? $ctx->subs : [] ?>
<?php if ($subFields): ?>
use app\framework\common\exception\ServiceException;
<?php endif ?>
<?php if ($ctx->master !== null && $ctx->php->saveHasTime): ?>
use app\framework\db\Db;
<?php endif ?>
<?php if ($ctx->php->saveHasLongList): ?>
use app\framework\web\binding\LongList;
<?php endif ?>
use app\framework\web\json\JsonBody;
<?php if ($ctx->php->saveHasDate): ?>
use app\framework\web\LocalDate;
<?php endif ?>
<?php if ($ctx->master === null): ?>
use app\framework\web\Validation;
<?php endif ?>

/**
<?php if ($ctx->master === null): ?>
 * 管理后台 - <?= $ctx->php->classComment ?>新增/修改 Request VO。
<?php if ($subFields): ?>
 *
 * 子表按 Java SaveReqVO 里的子表 DO 属性绑定：一对多是数组，一对一是对象，不做参数校验。
<?php endif ?>
<?php else: ?>
 * <?= $ctx->php->classComment ?>的请求体：Java 按子表 DO 绑定（所有字段都可写），不做参数校验。
<?php endif ?>
 */
final readonly class <?= $ctx->php->name ?>SaveReqVO
{
    private const array TYPES = [
        <?= $ctx->php->pkKeyLiteral ?> => 'long',
<?php foreach ($ctx->php->saveColumns as $c): ?>
        <?= $c->php->keyLiteral ?> => '<?= $c->php->jsonType ?>',
<?php endforeach ?>
<?php foreach ($subFields as $s): ?>
        <?= $s->fieldLiteral ?> => 'raw',
<?php endforeach ?>
    ];

<?php if ($ctx->php->saveCollections || array_filter($subFields, static fn($s): bool => $s->many)): ?>
    /**
<?php foreach ($ctx->php->saveCollections as $c): ?>
     * @param <?= $c->php->docType ?> $<?= $c->php->prop ?><?= "\n" ?>
<?php endforeach ?>
<?php foreach ($subFields as $s): ?>
<?php if ($s->many): ?>
     * @param list<<?= $s->php->name ?>SaveReqVO>|null $<?= $s->fieldProp ?><?= "\n" ?>
<?php endif ?>
<?php endforeach ?>
     */
<?php endif ?>
    public function __construct(
        public ?int $<?= $ctx->php->pkProp ?>,
<?php foreach ($ctx->php->saveColumns as $c): ?>
        public <?= $c->php->type ?> $<?= $c->php->prop ?>,<?= $c->php->lineComment ?><?= "\n" ?>
<?php endforeach ?>
<?php foreach ($subFields as $s): ?>
<?php if ($s->many): ?>
        public ?array $<?= $s->fieldProp ?>, // <?= $s->php->classComment ?>列表
<?php else: ?>
        public ?<?= $s->php->name ?>SaveReqVO $<?= $s->fieldProp ?>,<?= $s->php->classComment === '' ? '' : ' // ' . $s->php->classComment ?><?= "\n" ?>
<?php endif ?>
<?php endforeach ?>
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
<?php if ($ctx->master === null): ?>
<?php foreach ($subFields as $s): ?>
<?php if ($s->many): ?>
        $<?= $s->fieldProp ?> = $data[<?= $s->fieldLiteral ?>] === null ? null : array_map(
            static fn(mixed $item): <?= $s->php->name ?>SaveReqVO => <?= $s->php->name ?>SaveReqVO::fromJson(self::subObject(<?= $s->fieldLiteral ?>, $item)),
            self::subList(<?= $s->fieldLiteral ?>, $data[<?= $s->fieldLiteral ?>]),
        );
<?php else: ?>
        $<?= $s->fieldProp ?> = $data[<?= $s->fieldLiteral ?>] === null ? null
            : <?= $s->php->name ?>SaveReqVO::fromJson(self::subObject(<?= $s->fieldLiteral ?>, $data[<?= $s->fieldLiteral ?>]));
<?php endif ?>
<?php endforeach ?>
        Validation::check($data, [
<?php foreach ($ctx->php->saveColumns as $c): ?>
<?php if (($c->php->rule !== '')): ?>
            <?= $c->php->keyLiteral ?> => [<?= $c->php->rule ?>],
<?php endif ?>
<?php endforeach ?>
        ]);
<?php endif ?>

        return new self(
            $data[<?= $ctx->php->pkKeyLiteral ?>],
<?php foreach ($ctx->php->saveColumns as $c): ?>
            <?= $c->php->bind ?>,
<?php endforeach ?>
<?php foreach ($subFields as $s): ?>
            $<?= $s->fieldProp ?>,
<?php endforeach ?>
        );
    }
<?php if ($ctx->master !== null): ?>

    /**
     * 要写入的列：主键与各字段（值为 null 的列由 Service 按 MyBatis Plus 的写法跳过）。
     *
     * @return array<string, mixed>
     */
    public function toRow(): array
    {
        $req = $this;

        return [
            <?= $ctx->php->pkColumnLiteral ?> => $req-><?= $ctx->php->pkProp ?>,
<?php foreach ($ctx->php->saveColumns as $c): ?>
            <?= $c->php->columnLiteral ?> => <?= $c->php->toRow ?>,
<?php endforeach ?>
        ];
    }
<?php endif ?>
<?php if ($subFields): ?>

    /**
     * 一对多子表的值必须是数组（Jackson 反序列化 List 失败时报「请求参数类型错误」）。
     *
     * @return list<mixed>
     */
    private static function subList(string $field, mixed $value): array
    {
        if (!is_array($value) || !array_is_list($value)) {
            throw ServiceException::typeMismatch($field);
        }

        return $value;
    }

    /**
     * 子表的值必须是对象；数组里的 null 成员 Java 绑定成 null，Service 设置关联字段时空指针，按系统异常。
     */
    private static function subObject(string $field, mixed $value): \stdClass
    {
        if ($value === null) {
            throw new \RuntimeException($field . ' 里有 null 成员');
        }
        if (!$value instanceof \stdClass) {
            throw ServiceException::typeMismatch($field);
        }

        return $value;
    }
<?php endif ?>
}
