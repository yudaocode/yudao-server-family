<?= "<?php\n" ?>

declare(strict_types=1);

namespace <?= $ctx->php->namespace ?>;

use app\framework\web\Access;
use app\framework\web\RouteTable;

/**
 * <?= $ctx->php->classComment ?>的路由<?php if (!$ctx->php->adminScene): ?>（用户 App：登记到 /app-api 的路由表）<?php endif ?>：在 route/ 下所属模块的路由文件（route/system.php、route/infra.php）里调用
 * `<?= $ctx->php->name ?>Routes::register($admin)`。导出 Excel（/export-excel）没有生成。
 */
final class <?= $ctx->php->name ?>Routes
{
    public static function register(RouteTable $routes): void
    {
<?= $ctx->php->routeLines ?><?= "\n" ?>
    }
}
