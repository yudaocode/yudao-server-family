<?php

declare(strict_types=1);

return [
    // 时区由 YUDAO_TIME_ZONE 显式配置（app/provider.php 设置），这里只给框架一个确定的默认值
    'default_timezone' => getenv('YUDAO_TIME_ZONE') ?: 'Asia/Shanghai',
    'app_debug' => false,
    'show_error_msg' => false,
    'error_message' => '系统异常',
    'exception_handle' => app\framework\web\exception\ExceptionHandle::class,
];
