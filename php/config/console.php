<?php

declare(strict_types=1);

// 命令行指令：php think <指令>
return [
    'commands' => [
        app\command\GatewayCommand::class,
        app\command\ApiRoutesCommand::class,
        app\command\JobCommand::class,
        app\command\JobRunCommand::class,
        app\command\DbCheckCommand::class,
    ],
];
