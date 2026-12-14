<?php

declare(strict_types=1);

namespace app\system\mail\smtp;

/**
 * 一封邮件：密送只进 RCPT，不进邮件头。
 */
final readonly class SmtpEnvelope
{
    /**
     * @param list<string> $to
     * @param list<string> $cc
     * @param list<string> $bcc
     */
    public function __construct(
        public string $fromName,
        public string $from,
        public array $to,
        public array $cc,
        public array $bcc,
        public string $subject,
        public string $html,
        public \DateTimeImmutable $date,
    ) {}
}
