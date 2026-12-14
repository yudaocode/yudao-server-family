<?php

declare(strict_types=1);

namespace app\system\mail\smtp;

/**
 * 发送的可替换项，默认值即生产配置。
 */
final readonly class SmtpOptions
{
    public function __construct(
        /** TLS 信任的根证书文件（PEM），空时用系统信任库 */
        public string $caFile = '',
        /** EHLO 用的本机名，空时取主机名（取不到时为 localhost） */
        public string $localName = '',
    ) {}
}
