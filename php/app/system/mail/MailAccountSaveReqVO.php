<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class MailAccountSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'mail' => 'string',
        'username' => 'string',
        'password' => 'string',
        'host' => 'string',
        'port' => 'int',
        'sslEnable' => 'bool',
        'starttlsEnable' => 'bool',
        'timeout' => 'int',
    ];

    public function __construct(
        public ?int $id,
        public string $mail,
        public string $username,
        public string $password,
        public string $host,
        public int $port,
        public bool $sslEnable,
        public bool $starttlsEnable,
        public int $timeout,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'mail' => [Validation::notNull('邮箱不能为空'), Validation::email('必须是 Email 格式')],
            'username' => [Validation::notNull('用户名不能为空')],
            'password' => [Validation::notNull('密码必填')],
            'host' => [Validation::notNull('SMTP 服务器域名不能为空')],
            'port' => [Validation::notNull('SMTP 服务器端口不能为空')],
            'sslEnable' => [Validation::notNull('是否开启 ssl 必填')],
            'starttlsEnable' => [Validation::notNull('是否开启 starttls 必填')],
            'timeout' => [
                Validation::notNull('SMTP 读取超时不能为空'),
                static fn(mixed $value): bool|string => $value === null || $value >= 0 ? true : 'SMTP 读取超时不能小于 0',
                static fn(mixed $value): bool|string => $value === null || $value <= 65535 ? true : 'SMTP 读取超时不能大于 65535',
            ],
        ]);

        return new self(
            $data['id'],
            (string) $data['mail'],
            (string) $data['username'],
            (string) $data['password'],
            (string) $data['host'],
            (int) $data['port'],
            (bool) $data['sslEnable'],
            (bool) $data['starttlsEnable'],
            (int) $data['timeout'],
        );
    }
}
