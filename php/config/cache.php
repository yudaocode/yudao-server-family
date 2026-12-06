<?php

declare(strict_types=1);

// ThinkPHP 启动需要一个缓存配置；业务缓存直接用 phpredis（framework/redis），不经框架缓存。
return [
    'default' => 'file',
    'stores' => [
        'file' => [
            'type' => 'File',
            'path' => sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'yudao-think-cache' . DIRECTORY_SEPARATOR,
        ],
    ],
];
