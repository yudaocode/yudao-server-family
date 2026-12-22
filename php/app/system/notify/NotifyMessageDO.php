<?php

declare(strict_types=1);

namespace app\system\notify;

use app\framework\db\Db;
use app\framework\web\json\RawJson;

/**
 * system_notify_message 的一行（Java NotifyMessageDO，继承 BaseDO，按租户隔离）。template_params 是
 * `Map<String, Object>` 的 JSON（JacksonTypeHandler），响应时读回后按 yudao ObjectMapper 重新写出。read_status 是 bit(1)。
 */
final readonly class NotifyMessageDO
{
    public function __construct(
        public int $id,
        public int $userId,
        public int $userType,
        public int $templateId,
        public string $templateCode,
        public string $templateNickname,
        public string $templateContent,
        public int $templateType,
        public ?string $templateParams,
        public bool $readStatus,
        public ?\DateTimeImmutable $readTime,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (int) $row['user_id'],
            (int) $row['user_type'],
            (int) $row['template_id'],
            (string) $row['template_code'],
            (string) $row['template_nickname'],
            (string) $row['template_content'],
            (int) $row['template_type'],
            $row['template_params'] === null ? null : (string) $row['template_params'],
            Db::bit($row['read_status']),
            Db::parseTime($row['read_time'] === null ? null : (string) $row['read_time'], $zone),
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * NotifyMessageRespVO。
     *
     * @return array{
     *     id: int, userId: int, userType: int, templateId: int, templateCode: string, templateNickname: string,
     *     templateContent: string, templateType: int, templateParams: ?RawJson, readStatus: bool,
     *     readTime: ?\DateTimeImmutable, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        $params = NotifyJson::decodeTemplateParams($this->templateParams);

        return [
            'id' => $this->id,
            'userId' => $this->userId,
            'userType' => $this->userType,
            'templateId' => $this->templateId,
            'templateCode' => $this->templateCode,
            'templateNickname' => $this->templateNickname,
            'templateContent' => $this->templateContent,
            'templateType' => $this->templateType,
            'templateParams' => $params === null ? null : new RawJson(NotifyJson::write($params)),
            'readStatus' => $this->readStatus,
            'readTime' => $this->readTime,
            'createTime' => $this->createTime,
        ];
    }
}
