<?php

declare(strict_types=1);

namespace app\system\sms\client;

/**
 * 请求短信渠道失败（同 Go `channelError`）：文案按阶段固定，不带请求地址（钉钉的 access_token 在 URL 里）与底层错误。
 */
final class ChannelException extends \RuntimeException
{
    public const string CONNECT = '连接短信渠道失败';
    public const string REQUEST = '请求短信渠道失败';
    public const string TIMEOUT = '请求短信渠道超时';
    public const string READ = '读取短信渠道响应失败';
    public const string NOT_JSON = '响应不是合法的 JSON';

    public function __construct(string $message, public readonly bool $timeout = false)
    {
        parent::__construct($message);
    }
}
