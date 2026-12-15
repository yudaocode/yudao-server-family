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
 * 影响与校准步骤（php/deploy/postgresql-after-import.sql）并以 1 退出；MySQL 用自增列，不检查。不改库、不推进序列。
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
        $lagging = false;
        foreach ($items as $item) {
            $output->writeln(($item['lagging'] ? '落后 ' : '') . SequenceCheck::describe($item));
            $lagging = $lagging || $item['lagging'];
        }

        return $lagging ? 1 : 0;
    }
}
