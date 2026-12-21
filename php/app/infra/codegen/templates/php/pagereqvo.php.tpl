<?= "<?php\n" ?>

declare(strict_types=1);

namespace <?= $ctx->php->namespace ?>;

use app\framework\web\binding\QueryBinder;
<?php if ($ctx->php->pageHasDate): ?>
use app\framework\web\LocalDate;
<?php endif ?>
<?php if (!$ctx->isTree()): ?>
use app\framework\web\PageParam;
<?php endif ?>

/**
 * 管理后台 - <?= $ctx->php->classComment ?><?= $ctx->isTree() ? '列表' : '分页' ?> Request VO。
 */
final readonly class <?= $ctx->php->name ?><?= $ctx->isTree() ? 'List' : 'Page' ?>ReqVO
{
<?php if ($ctx->php->pageTimeRanges): ?>
    /**
<?php foreach ($ctx->php->pageTimeRanges as $c): ?>
     * @param <?= $c->php->queryDocType ?> $<?= $c->php->prop ?><?= "\n" ?>
<?php endforeach ?>
     */
<?php endif ?>
    public function __construct(
<?php if (!$ctx->isTree()): ?>
        public PageParam $page,
<?php endif ?>
<?php foreach ($ctx->php->pageColumns as $c): ?>
        public <?= $c->php->queryType ?> $<?= $c->php->prop ?>,<?= $c->php->lineComment ?><?= "\n" ?>
<?php endforeach ?>
    ) {}

    /**
     * 先逐个转换查询参数，再执行校验（Spring 数据绑定加 @Valid）。
     */
    public static function fromQuery(QueryBinder $binder<?php if (!$ctx->isTree()): ?>, bool $export = false<?php endif ?>): self
    {
<?php if (!$ctx->isTree()): ?>
        $page = $binder->page(true);
<?php endif ?>
        $req = new self(
<?php if (!$ctx->isTree()): ?>
            $export ? new PageParam($page->pageNo, PageParam::PAGE_SIZE_NONE) : $page,
<?php endif ?>
<?php foreach ($ctx->php->pageColumns as $c): ?>
            <?= $c->php->queryBind ?>,
<?php endforeach ?>
        );
        $binder->check();

        return $req;
    }
}
