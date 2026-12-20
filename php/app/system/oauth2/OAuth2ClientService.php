<?php

declare(strict_types=1);

namespace app\system\oauth2;

use app\framework\common\enums\CommonStatus;
use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use app\system\enums\ErrorCode;
use app\system\notify\NotifyJson;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * OAuth2 客户端（Java OAuth2ClientServiceImpl）。system_oauth2_client 没有 tenant_id 列（@TenantIgnore）。
 * 与 Java 的差异：Java 按 oauth_client 缓存客户端（增删改清空缓存），这里每次查库。
 */
final class OAuth2ClientService
{
    private const string TABLE = 'system_oauth2_client';

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly YudaoConfig $config,
    ) {}

    private function query(): BaseQuery
    {
        return Db::notDeleted(Db::table($this->conn, self::TABLE), self::TABLE);
    }

    /**
     * 客户端存在且启用（不校验密钥、授权类型、scope 与回调地址，登录与刷新都不传）。
     *
     * @return array{clientId: string, accessTokenValiditySeconds: int, refreshTokenValiditySeconds: int}
     */
    public function validOAuthClient(string $clientId): array
    {
        $row = $this->query()->where('client_id', '=', $clientId)->order('id')->limit(1)->find();
        if ($row === null) {
            throw ServiceException::of(ErrorCode::oauth2ClientNotExists());
        }
        if ((int) $row['status'] === CommonStatus::DISABLE) {
            throw ServiceException::of(ErrorCode::oauth2ClientDisable());
        }

        return [
            'clientId' => (string) $row['client_id'],
            'accessTokenValiditySeconds' => (int) $row['access_token_validity_seconds'],
            'refreshTokenValiditySeconds' => (int) $row['refresh_token_validity_seconds'],
        ];
    }

    /**
     * OAuth2ClientServiceImpl#createOAuth2Client：先查 client_id 是否已被占用，再按请求的字段照写（BeanUtils 同名复制，
     * 含 id；null 的列不写）。
     */
    public function createOAuth2Client(?int $operator, OAuth2ClientSaveReqVO $req): int
    {
        $this->validateClientIdExists(null, $req->clientId);
        $row = [
            'id' => $req->id, 'client_id' => $req->clientId, 'secret' => $req->secret, 'name' => $req->name, 'logo' => $req->logo,
            'description' => $req->description, 'status' => $req->status,
            'access_token_validity_seconds' => $req->accessTokenValiditySeconds,
            'refresh_token_validity_seconds' => $req->refreshTokenValiditySeconds,
        ];
        $row += self::listValues($req);
        $row['additional_information'] = $req->additionalInformation;

        return Db::insertRow($this->conn, self::TABLE, $row, $operator, $this->config->now());
    }

    /**
     * OAuth2ClientServiceImpl#updateOAuth2Client：id 为 null 时 selectById 查不到，报不存在；updateById 只写非 null 的字段
     * （列表为 null 时不改，空数组写 `[]`）。
     */
    public function updateOAuth2Client(?int $operator, OAuth2ClientSaveReqVO $req): void
    {
        if ($req->id === null) {
            throw ServiceException::of(ErrorCode::oauth2ClientNotExists());
        }
        $this->validateOAuth2ClientExists($req->id);
        $this->validateClientIdExists($req->id, $req->clientId);
        $values = [
            'client_id' => $req->clientId, 'secret' => $req->secret, 'name' => $req->name, 'logo' => $req->logo,
            'description' => $req->description, 'status' => $req->status,
            'access_token_validity_seconds' => $req->accessTokenValiditySeconds,
            'refresh_token_validity_seconds' => $req->refreshTokenValiditySeconds,
        ];
        $values += self::listValues($req);
        $values['additional_information'] = $req->additionalInformation;
        $values = array_filter($values, static fn(mixed $value): bool => $value !== null);
        Db::updateRow($this->query()->where('id', '=', $req->id), $values, $operator, $this->config->now());
    }

    /**
     * OAuth2ClientServiceImpl#deleteOAuth2Client：先校验存在，逻辑删除同时写 updater 与 update_time。
     */
    public function deleteOAuth2Client(?int $operator, int $id): void
    {
        $this->validateOAuth2ClientExists($id);
        Db::markDeletedBy($this->query()->where('id', '=', $id), self::TABLE, $operator, $this->config->now());
    }

    /**
     * OAuth2ClientServiceImpl#deleteOAuth2ClientList：deleteByIds，不校验存在；null 成员匹配不到行。
     *
     * @param list<int> $ids
     */
    public function deleteOAuth2ClientList(?int $operator, array $ids): void
    {
        if ($ids !== []) {
            Db::markDeletedBy($this->query()->whereIn('id', $ids), self::TABLE, $operator, $this->config->now());
        }
    }

    public function getOAuth2Client(int $id): ?OAuth2ClientDO
    {
        $row = $this->query()->where('id', '=', $id)->limit(1)->find();

        return $row === null ? null : OAuth2ClientDO::fromRow($row, $this->config->zone());
    }

    /**
     * OAuth2ClientMapper#selectPage：name 模糊、status 精确，按 id 倒序。
     *
     * @return array{0: int, 1: list<OAuth2ClientDO>}
     */
    public function getOAuth2ClientPage(PageParam $page, ?string $name, ?int $status): array
    {
        [$total, $rows] = $page->paginate(
            fn(): BaseQuery => Db::eqIfPresent(Db::likeIfPresent($this->query(), 'name', $name), 'status', $status),
            ['id' => 'desc'],
        );
        $zone = $this->config->zone();

        return [$total, array_values(array_map(static fn(array $row): OAuth2ClientDO => OAuth2ClientDO::fromRow($row, $zone), $rows))];
    }

    private function validateOAuth2ClientExists(int $id): void
    {
        if ($this->getOAuth2Client($id) === null) {
            throw ServiceException::of(ErrorCode::oauth2ClientNotExists());
        }
    }

    /**
     * OAuth2ClientServiceImpl#validateClientIdExists：selectByClientId 查到另一条（或新建时查到任何一条）即报编号已存在。
     * 库里同一 client_id 有多行时取第一行（Java selectOne 报系统异常，同 Go）。
     */
    private function validateClientIdExists(?int $id, string $clientId): void
    {
        $row = $this->query()->where('client_id', '=', $clientId)->order('id')->limit(1)->find();
        if ($row !== null && ($id === null || (int) $row['id'] !== $id)) {
            throw ServiceException::of(ErrorCode::oauth2ClientExists());
        }
    }

    /**
     * 六个列表列按 JacksonTypeHandler 写库：null 为 null（由调用方决定写不写），否则 JSON 数组。
     *
     * @return array<string, string|null>
     */
    private static function listValues(OAuth2ClientSaveReqVO $req): array
    {
        $values = [];
        foreach (OAuth2ClientDO::LIST_COLUMNS as $field => $column) {
            $list = $req->lists[$field] ?? null;
            $values[$column] = $list === null ? null : NotifyJson::encodeParams($list);
        }

        return $values;
    }
}
