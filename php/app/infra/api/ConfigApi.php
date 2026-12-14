<?php

declare(strict_types=1);

namespace app\infra\api;

use app\infra\config\ConfigService;

/**
 * 参数配置 API（Java ConfigApi / ConfigApiImpl），供 system 读取参数配置。
 */
final class ConfigApi
{
    public function __construct(private readonly ConfigService $configs) {}

    /**
     * ConfigApiImpl#getConfigValueByKey：配置不存在时为 null；同 key 多行未删除时按系统异常（selectOne）。
     */
    public function getConfigValueByKey(string $key): ?string
    {
        return $this->configs->getConfigByKey($key)?->value;
    }
}
