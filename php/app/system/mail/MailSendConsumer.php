<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\web\AfterResponse;

/**
 * ThinkPHP 同步派发事件，SMTP 投递留到本次请求的 HttpEnd。
 */
final readonly class MailSendConsumer
{
    public function __construct(
        private AfterResponse $afterResponse,
        private MailSendService $service,
    ) {}

    public function handle(MailSendMessage $message): void
    {
        $this->afterResponse->defer('doSendMail', function () use ($message): void {
            $this->service->doSendMail($message);
        });
    }
}
