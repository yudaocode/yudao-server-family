<?php

declare(strict_types=1);

use app\system\mail\MailSendConsumer;
use app\system\mail\MailSendMessage;

return [
    'listen' => [
        MailSendMessage::class => [MailSendConsumer::class],
    ],
];
