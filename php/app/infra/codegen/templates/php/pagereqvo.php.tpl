<?= "<?php\n" ?>

declare(strict_types=1);

namespace <?= $ctx->php->namespace ?>;

use app\framework\web\binding\QueryBinder;
<?php if ($ctx->php->pageHasDate): ?>
use app\framework\web\LocalDate;
<?php endif ?>
use app\framework\web\PageParam;

/**
 * 管理后台 - <?= $ctx->php->classComment ?>分页 Request VO。
 */
final readonly class <?= $ctx->php->name ?>PageReqVO
{
<?php if ($ctx->php->pageTimeRanges): ?>
    /**
<?php foreach ($ctx->php->pageTimeRanges as $c): ?>
     * @param <?= $c->php->queryDocType ?> $<?= $c->php->prop ?><?= "\n" ?>
<?php endforeach ?>
     */
<?php endif ?>
    public function __construct(
        public PageParam $page,
<?php foreach ($ctx->php->pageColumns as $c): ?>
        public <?= $c->php->queryType ?> $<?= $c->php->prop ?>,<?= $c->php->lineComment ?><?= "\n" ?>
<?php endforeach ?>
    ) {}

    /**
     * 先逐个转换查询参数，再执行分页参数的校验（Spring 数据绑定加 @Valid）。
     */
    public static function fromQuery(QueryBinder $binder): self
    {
        $req = new self(
            $binder->page(true),
<?php foreach ($ctx->php->pageColumns as $c): ?>
            <?= $c->php->queryBind ?>,
<?php endforeach ?>
        );
        $binder->check();

        return $req;
    }
}
