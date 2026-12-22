<?php

declare(strict_types=1);

namespace app\system\social;

use app\framework\db\Db;
use app\system\social\provider\SocialCredentials;

/**
 * system_social_client 的一行（Java SocialClientDO，继承 TenantBaseDO，按租户隔离）。
 */
final readonly class SocialClientDO
{
    public function __construct(
        public int $id,
        public string $name,
        public int $socialType,
        public int $userType,
        public string $clientId,
        public string $clientSecret,
        public ?string $agentId,
        public ?string $publicKey,
        public int $status,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (string) $row['name'],
            (int) $row['social_type'],
            (int) $row['user_type'],
            (string) $row['client_id'],
            (string) $row['client_secret'],
            $row['agent_id'] === null ? null : (string) $row['agent_id'],
            $row['public_key'] === null ? null : (string) $row['public_key'],
            (int) $row['status'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    public function credentials(): SocialCredentials
    {
        return new SocialCredentials($this->clientId, $this->clientSecret, $this->agentId ?? '', $this->publicKey ?? '');
    }

    /**
     * 凭据指纹：数据行编号与应用编号、密钥、agentId、公钥按长度前缀（8 字节大端）拼接后的 SHA-256（同 Go
     * clientFingerprint）。同一数据行原地换了凭据时随之改变，只改名称等其它列时不变；只存摘要，不存凭据本身。
     */
    public function fingerprint(): string
    {
        $context = hash_init('sha256');
        foreach ([(string) $this->id, $this->clientId, $this->clientSecret, $this->agentId ?? '', $this->publicKey ?? ''] as $part) {
            hash_update($context, pack('J', strlen($part)) . $part);
        }

        return hash_final($context);
    }

    /**
     * SocialClientRespVO：与 Java 一样返回密钥（编辑表单回显）。
     *
     * @return array{
     *     id: int, name: string, socialType: int, userType: int, clientId: string, clientSecret: string,
     *     agentId: ?string, publicKey: ?string, status: int, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'name' => $this->name,
            'socialType' => $this->socialType,
            'userType' => $this->userType,
            'clientId' => $this->clientId,
            'clientSecret' => $this->clientSecret,
            'agentId' => $this->agentId,
            'publicKey' => $this->publicKey,
            'status' => $this->status,
            'createTime' => $this->createTime,
        ];
    }
}
