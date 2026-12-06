<?php

declare(strict_types=1);

// 应用日志用 Monolog（framework/log）；框架自身的日志通道不落盘。
return [
    'default' => 'file',
    'level' => [],
    'type_channel' => [],
    'close' => true,
    'channels' => [
        'file' => [
            'type' => 'File',
            'path' => sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'yudao-think-log' . DIRECTORY_SEPARATOR,
        ],
    ],
];
