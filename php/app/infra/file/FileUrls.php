<?php

declare(strict_types=1);

namespace app\infra\file;

use app\framework\web\HttpUtils;

/**
 * 存储器返回的访问 URL（AbstractFileClient#formatFileUrl）。
 */
final class FileUrls
{
    /**
     * `StrUtil.format("{}/admin-api/infra/file/{}/get/{}", domain, 配置编号, HttpUtils.encodeUrlPath(path))`，由下载
     * 接口读取。domain 为 null（历史配置）时 hutool 按 "null" 写入。
     */
    public static function format(?string $domain, int $configId, string $path): string
    {
        return ($domain ?? 'null') . '/admin-api/infra/file/' . $configId . '/get/' . HttpUtils::encodeUrlPath($path);
    }
}
