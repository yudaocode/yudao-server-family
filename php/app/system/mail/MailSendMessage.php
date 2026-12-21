<?php

declare(strict_types=1);

namespace app\system\mail;

/**
 * 模板渲染后的邮件发送事件。账号凭据由投递时重新读取，日志只记录编号。
 */
final readonly class MailSendMessage
{
    /**
     * @param list<string> $to
     * @param list<string> $cc
     * @param list<string> $bcc
     */
    public function __construct(
        public ?int $operator,
        public int $logId,
        public int $accountId,
        public ?string $nickname,
        public string $title,
        public string $content,
        public array $to,
        public array $cc,
        public array $bcc,
    ) {}
}
