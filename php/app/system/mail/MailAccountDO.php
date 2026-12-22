<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\db\Db;
use app\framework\web\Validation;
use app\system\mail\smtp\SmtpAccount;

/**
 * system_mail_account 的一行（Java MailAccountDO，表不带租户）。密码明文存储、接口原样返回（同 Java，编辑回显）。
 */
final readonly class MailAccountDO
{
    public function __construct(
        public int $id,
        public string $mail,
        public string $username,
        public string $password,
        public string $host,
        public int $port,
        public bool $sslEnable,
        public bool $starttlsEnable,
        public int $timeout,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (string) $row['mail'],
            (string) $row['username'],
            (string) $row['password'],
            (string) $row['host'],
            (int) $row['port'],
            Db::bit($row['ssl_enable']),
            Db::bit($row['starttls_enable']),
            (int) $row['timeout'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * MailAccountRespVO。
     *
     * @return array{
     *     id: int, mail: string, username: string, password: string, host: string, port: int, sslEnable: bool,
     *     starttlsEnable: bool, timeout: int, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'mail' => $this->mail,
            'username' => $this->username,
            'password' => $this->password,
            'host' => $this->host,
            'port' => $this->port,
            'sslEnable' => $this->sslEnable,
            'starttlsEnable' => $this->starttlsEnable,
            'timeout' => $this->timeout,
            'createTime' => $this->createTime,
        ];
    }

    /**
     * MailAccountSimpleRespVO。
     *
     * @return array{id: int, mail: string}
     */
    public function toSimpleRespVO(): array
    {
        return ['id' => $this->id, 'mail' => $this->mail];
    }

    /**
     * MailSendServiceImpl#buildMailAccount 加上 Hutool 6.0.0-M22 MailAccount#defaultIfEmpty 的回退：用户名为
     * StrUtil.isBlank 时用发件邮箱，主机为空白时用 `smtp.` 加发件邮箱 `@` 之后的部分（同 Go smtpAccountOf）。
     */
    public function smtpAccount(): SmtpAccount
    {
        $host = $this->host;
        if (Validation::isHutoolBlank($host)) {
            $at = strpos($this->mail, '@');
            $host = 'smtp.' . ($at === false ? $this->mail : substr($this->mail, $at + 1));
        }
        $username = Validation::isHutoolBlank($this->username) ? $this->mail : $this->username;

        return new SmtpAccount($host, $this->port, $username, $this->password, $this->sslEnable, $this->starttlsEnable, $this->timeout);
    }
}
