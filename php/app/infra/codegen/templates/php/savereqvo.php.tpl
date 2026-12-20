<?= "<?php\n" ?>

declare(strict_types=1);

namespace <?= $ctx->php->namespace ?>;

<?php if ($ctx->php->saveHasLongList): ?>
use app\framework\web\binding\LongList;
<?php endif ?>
use app\framework\web\json\JsonBody;
<?php if ($ctx->php->saveHasDate): ?>
use app\framework\web\LocalDate;
<?php endif ?>
use app\framework\web\Validation;

/**
 * 管理后台 - <?= $ctx->php->classComment ?>新增/修改 Request VO。
 */
final readonly class <?= $ctx->php->name ?>SaveReqVO
{
    private const array TYPES = [
        <?= $ctx->php->pkKeyLiteral ?> => 'long',
<?php foreach ($ctx->php->saveColumns as $c): ?>
        <?= $c->php->keyLiteral ?> => '<?= $c->php->jsonType ?>',
<?php endforeach ?>
    ];

<?php if ($ctx->php->saveCollections): ?>
    /**
<?php foreach ($ctx->php->saveCollections as $c): ?>
     * @param <?= $c->php->docType ?> $<?= $c->php->prop ?><?= "\n" ?>
<?php endforeach ?>
     */
<?php endif ?>
    public function __construct(
        public ?int $<?= $ctx->php->pkProp ?>,
<?php foreach ($ctx->php->saveColumns as $c): ?>
        public <?= $c->php->type ?> $<?= $c->php->prop ?>,<?= $c->php->lineComment ?><?= "\n" ?>
<?php endforeach ?>
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
<?php foreach ($ctx->php->saveColumns as $c): ?>
<?php if (($c->php->rule !== '')): ?>
            <?= $c->php->keyLiteral ?> => [<?= $c->php->rule ?>],
<?php endif ?>
<?php endforeach ?>
        ]);

        return new self(
            $data[<?= $ctx->php->pkKeyLiteral ?>],
<?php foreach ($ctx->php->saveColumns as $c): ?>
            <?= $c->php->bind ?>,
<?php endforeach ?>
        );
    }
}
