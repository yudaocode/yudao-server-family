<?php

declare(strict_types=1);

namespace app\system\oauth2;

use app\framework\db\Db;
use app\system\notify\NotifyJson;

/**
 * system_oauth2_client 的一行（Java OAuth2ClientDO，@TenantIgnore）。六个列表列是 JacksonTypeHandler 的 `List<String>`，
 * 读取时才解析（同站内信模板的参数列），解析失败让读到该行的接口按系统异常。
 */
final readonly class OAuth2ClientDO
{
    public const array LIST_COLUMNS = [
        'redirectUris' => 'redirect_uris',
        'authorizedGrantTypes' => 'authorized_grant_types',
        'scopes' => 'scopes',
        'autoApproveScopes' => 'auto_approve_scopes',
        'authorities' => 'authorities',
        'resourceIds' => 'resource_ids',
    ];

    /**
     * @param array<string, string|null> $lists 列表字段（LIST_COLUMNS 的键）→ 库里的 JSON 文本
     */
    public function __construct(
        public int $id,
        public string $clientId,
        public string $secret,
        public string $name,
        public string $logo,
        public ?string $description,
        public int $status,
        public int $accessTokenValiditySeconds,
        public int $refreshTokenValiditySeconds,
        public array $lists,
        public ?string $additionalInformation,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        $lists = [];
        foreach (self::LIST_COLUMNS as $field => $column) {
            $lists[$field] = $row[$column] === null ? null : (string) $row[$column];
        }

        return new self(
            (int) $row['id'],
            (string) $row['client_id'],
            (string) $row['secret'],
            (string) $row['name'],
            (string) $row['logo'],
            $row['description'] === null ? null : (string) $row['description'],
            (int) $row['status'],
            (int) $row['access_token_validity_seconds'],
            (int) $row['refresh_token_validity_seconds'],
            $lists,
            $row['additional_information'] === null ? null : (string) $row['additional_information'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * OAuth2ClientRespVO（字段顺序同 VO 声明）。
     *
     * @return array{
     *     id: int, clientId: string, secret: string, name: string, logo: string, description: ?string, status: int,
     *     accessTokenValiditySeconds: int, refreshTokenValiditySeconds: int, redirectUris: list<string|null>|null,
     *     authorizedGrantTypes: list<string|null>|null, scopes: list<string|null>|null,
     *     autoApproveScopes: list<string|null>|null, authorities: list<string|null>|null,
     *     resourceIds: list<string|null>|null, additionalInformation: ?string, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'clientId' => $this->clientId,
            'secret' => $this->secret,
            'name' => $this->name,
            'logo' => $this->logo,
            'description' => $this->description,
            'status' => $this->status,
            'accessTokenValiditySeconds' => $this->accessTokenValiditySeconds,
            'refreshTokenValiditySeconds' => $this->refreshTokenValiditySeconds,
            'redirectUris' => NotifyJson::decodeParams($this->lists['redirectUris'] ?? null),
            'authorizedGrantTypes' => NotifyJson::decodeParams($this->lists['authorizedGrantTypes'] ?? null),
            'scopes' => NotifyJson::decodeParams($this->lists['scopes'] ?? null),
            'autoApproveScopes' => NotifyJson::decodeParams($this->lists['autoApproveScopes'] ?? null),
            'authorities' => NotifyJson::decodeParams($this->lists['authorities'] ?? null),
            'resourceIds' => NotifyJson::decodeParams($this->lists['resourceIds'] ?? null),
            'additionalInformation' => $this->additionalInformation,
            'createTime' => $this->createTime,
        ];
    }
}
