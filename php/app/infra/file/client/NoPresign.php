<?php

declare(strict_types=1);

namespace app\infra\file\client;

/**
 * FileClient 两个预签名方法的默认实现（Java FileClient 接口的 default 方法抛 UnsupportedOperationException「不支持的
 * 操作」，按系统异常），除 S3 外的存储器使用。
 */
trait NoPresign
{
    public function presignPutUrl(string $path): string
    {
        throw new \BadMethodCallException('不支持的操作');
    }

    public function presignGetUrl(string $url, ?int $expirationSeconds): string
    {
        throw new \BadMethodCallException('不支持的操作');
    }
}
