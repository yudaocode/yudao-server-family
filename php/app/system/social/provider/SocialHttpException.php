<?php

declare(strict_types=1);

namespace app\system\social\provider;

/**
 * 社交平台请求的传输失败。message 只是固定分类（超时、连接失败等，只写运行日志），不含请求地址（查询串里有密钥、令牌与
 * 授权码）与底层错误文本。
 */
final class SocialHttpException extends \RuntimeException
{
    public const string TOO_LARGE = '响应体超过上限';

    public function __construct(string $category, public readonly int $status = 0)
    {
        parent::__construct($category);
    }
}
