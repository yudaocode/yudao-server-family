<?php

declare(strict_types=1);

namespace app\system\social;

use app\framework\db\Db;
use app\system\social\provider\SocialSanitize;

/**
 * system_social_user 的一行（Java SocialUserDO，按租户隔离）。token、code、state 不读出：PHP 不保存它们，库里 Java 写入
 * 的旧值也不返回。
 */
final readonly class SocialUserDO
{
    public function __construct(
        public int $id,
        public int $type,
        public string $openid,
        public string $rawTokenInfo,
        public string $nickname,
        public ?string $avatar,
        public string $rawUserInfo,
        public ?\DateTimeImmutable $createTime,
        public ?\DateTimeImmutable $updateTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (int) $row['type'],
            (string) $row['openid'],
            (string) $row['raw_token_info'],
            (string) $row['nickname'],
            $row['avatar'] === null ? null : (string) $row['avatar'],
            (string) $row['raw_user_info'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
            Db::parseTime($row['update_time'] === null ? null : (string) $row['update_time'], $zone),
        );
    }

    /**
     * SocialUserRespVO（详情、分页）：token、code、state 为 null，原始数据去掉凭据字段、不是合法 JSON 时为 null。
     *
     * @return array{
     *     id: int, type: int, openid: string, token: null, rawTokenInfo: ?string, nickname: string, avatar: ?string,
     *     rawUserInfo: ?string, code: null, state: null, createTime: ?\DateTimeImmutable,
     *     updateTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'type' => $this->type,
            'openid' => $this->openid,
            'token' => null,
            'rawTokenInfo' => SocialSanitize::scrubJson($this->rawTokenInfo),
            'nickname' => $this->nickname,
            'avatar' => $this->avatar,
            'rawUserInfo' => SocialSanitize::scrubJson($this->rawUserInfo),
            'code' => null,
            'state' => null,
            'createTime' => $this->createTime,
            'updateTime' => $this->updateTime,
        ];
    }

    /**
     * get-bind-list 的精简信息：只填编号、类型、openid、昵称、头像，其余为 null（同 Java）。
     *
     * @return array{
     *     id: int, type: int, openid: string, token: null, rawTokenInfo: ?string, nickname: string, avatar: ?string,
     *     rawUserInfo: ?string, code: null, state: null, createTime: null, updateTime: null,
     * }
     */
    public function toBriefRespVO(): array
    {
        return [
            'id' => $this->id,
            'type' => $this->type,
            'openid' => $this->openid,
            'token' => null,
            'rawTokenInfo' => null,
            'nickname' => $this->nickname,
            'avatar' => $this->avatar,
            'rawUserInfo' => null,
            'code' => null,
            'state' => null,
            'createTime' => null,
            'updateTime' => null,
        ];
    }
}
