<?php

declare(strict_types=1);

namespace app\system\mail\smtp;

/**
 * 一步操作的失败（SmtpSender 内部使用，由它加上阶段转成 SmtpSendException）：reason 是归一化的原因；timeout 为 true 时是
 * 单步超时；replyCode 是服务端应答码（应答不符合期望时）。
 */
final class SmtpFailure extends \RuntimeException
{
    public const string AUTH_NO_MECHANISM = '服务器没有声明 LOGIN 或 PLAIN 认证';
    public const string AUTH_PLAIN_CHALLENGE = '服务器对 PLAIN 认证要求继续应答';
    public const string AUTH_LOGIN_EXTRA_REPLY = 'LOGIN 认证的应答次数过多';
    public const string PROTOCOL = '服务器应答无法解析';
    public const string CLOSED = '连接被服务器关闭';
    public const string NETWORK = '网络错误';

    public function __construct(
        public readonly string $reason,
        public readonly bool $timeout = false,
        public readonly ?int $replyCode = null,
    ) {
        parent::__construct($reason);
    }

    public static function timeout(): self
    {
        return new self('', true);
    }

    /**
     * 应答码与期望不符（textproto.Error）：4xx 暂时拒绝、5xx 永久拒绝，其它为应答异常。
     */
    public static function reply(int $code): self
    {
        $kind = match (intdiv($code, 100)) {
            4 => '服务器暂时拒绝',
            5 => '服务器永久拒绝',
            default => '服务器应答异常',
        };

        return new self($kind . '，应答码 ' . $code, false, $code);
    }
}
