<?= "<?php\n" ?>

declare(strict_types=1);

namespace <?= $ctx->php->namespace ?>;

use app\framework\common\exception\ErrorCode as Code;

/**
 * TODO 待办：请把下面的错误码移到本模块的 ErrorCode（对应 Java ErrorCodeConstants），并给「TODO 补充编号」设置错误码编号！！！
 */
final class <?= $ctx->php->name ?>ErrorCode
{
    // ========== <?= $ctx->php->classComment ?> TODO 补充编号 ==========

    public static function <?= $ctx->php->errorMethod ?>(): Code
    {
        return new Code(1_000_000_000 /* TODO 补充编号 */, <?= $ctx->php->notExistsLiteral ?>);
    }
<?php if ($ctx->isErp()): ?>
<?php foreach ($ctx->subs as $s): ?>

    public static function <?= $s->php->errorMethod ?>(): Code
    {
        return new Code(1_000_000_000 /* TODO 补充编号 */, <?= $s->php->notExistsLiteral ?>);
    }
<?php if (!$s->many): ?>

    public static function <?= $s->php->existsMethod ?>(): Code
    {
        return new Code(1_000_000_000 /* TODO 补充编号 */, <?= $s->php->existsLiteral ?>);
    }
<?php endif ?>
<?php endforeach ?>
<?php endif ?>
}
