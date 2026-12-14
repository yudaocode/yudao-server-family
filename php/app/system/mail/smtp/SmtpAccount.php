<?php

declare(strict_types=1);

namespace app\system\mail\smtp;

/**
 * 发件账号（MailSendServiceImpl#buildMailAccount：总是开启认证）。
 */
final readonly class SmtpAccount
{
    public function __construct(
        public string $host,
        public int $port,
        public string $username,
        public string $password,
        /** 隐式 TLS（mail.smtp.ssl.enable） */
        public bool $ssl,
        /** 服务端支持时升级（mail.smtp.starttls.enable，不强制） */
        public bool $startTls,
        /** 每一步的时限（毫秒），0 时 60 秒 */
        public int $timeoutMillis,
    ) {}
}
