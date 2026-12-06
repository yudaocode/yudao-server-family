<?php

declare(strict_types=1);

// 只用显式路由，按 Java 的路径语义匹配：区分大小写、整段匹配、不去掉 URL 后缀与结尾斜杠，不做默认 URL 调度。
return [
    'pathinfo_depr' => '/',
    'url_html_suffix' => false,
    'url_route_must' => true,
    'url_case_sensitive' => true,
    'route_complete_match' => true,
    'remove_slash' => false,
    'url_lazy_route' => false,
    'route_rule_merge' => false,
    'route_check_cache' => false,
    'controller_suffix' => false,
    'empty_controller' => '',
];
