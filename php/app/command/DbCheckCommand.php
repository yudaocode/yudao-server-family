<?php

declare(strict_types=1);

namespace app\command;

use app\framework\config\YudaoConfig;
use app\framework\db\ConnectionFactory;
use app\framework\db\SequenceCheck;
use think\console\Command;
use think\console\Input;
use think\console\Output;

/**
 * 只读诊断主业务库：`php think yudao:db-check`。PostgreSQL 时检查序列是否落后于已用编号（SequenceCheck），落后时输出
 * 影响与校准步骤（php/deploy/postgresql-after-import.sql）并以 1 退出；判断不了时（账号读不到序列的下一个值、序列步长不是 1，
 * 或候选表对当前账号启用了行级安全、读不到；单张表读不到不中断其余检查）以 2 退出，不算通过（2026-12-15，复核 5cf1aca：原先读不到下一个值时以 0 退出、行级安全下按可见
 * 的行报正常）；都正常时以 0 退出。MySQL 用自增列，不检查。不改库、不推进序列。
 *
 * FPM 没有进程级的启动钩子，部署时在导入、校准之后与启动服务之前运行它；调度进程（`yudao:job`）启动时也做同样的检查，
 * 落后只记警告、照常启动。
 */
final class DbCheckCommand extends Command
{
    protected function configure(): void
    {
        $this->setName('yudao:db-check')->setDescription('只读诊断主业务库（PostgreSQL 序列是否落后于已用编号）');
    }

    protected function execute(Input $input, Output $output): int
    {
        $config = $this->app->make(YudaoConfig::class);
        assert($config instanceof YudaoConfig);
        $conn = ConnectionFactory::connect($config);
        $items = SequenceCheck::inspect($conn);
        if ($items === []) {
            $output->writeln('主业务库不是 PostgreSQL，没有要检查的序列');

            return 0;
        }
        [$lagging, $undetermined] = [false, false];
        foreach ($items as $item) {
            $prefix = $item['lagging'] ? '落后 ' : (SequenceCheck::undetermined($item) ? '未判断 ' : '');
            $output->writeln($prefix . SequenceCheck::describe($item));
            $lagging = $lagging || $item['lagging'];
            $undetermined = $undetermined || SequenceCheck::undetermined($item);
        }

        return $lagging ? 1 : ($undetermined ? 2 : 0);
    }
}
