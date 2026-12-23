<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\db\Db;
use app\system\notify\NotifyJson;

/**
 * system_sms_template 的一行（Java SmsTemplateDO，@TenantIgnore）。params 列是参数名的 JSON 数组（JacksonTypeHandler），
 * 读取时才解析，解析失败让读到该行的接口按系统异常。
 */
final readonly class SmsTemplateDO
{
    public function __construct(
        public int $id,
        public int $type,
        public int $status,
        public string $code,
        public string $name,
        public string $content,
        public ?string $params,
        public ?string $remark,
        public string $apiTemplateId,
        public int $channelId,
        public string $channelCode,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (int) $row['type'],
            (int) $row['status'],
            (string) $row['code'],
            (string) $row['name'],
            (string) $row['content'],
            $row['params'] === null ? null : (string) $row['params'],
            $row['remark'] === null ? null : (string) $row['remark'],
            (string) $row['api_template_id'],
            (int) $row['channel_id'],
            (string) $row['channel_code'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * SmsTemplateRespVO。
     *
     * @return array{
     *     id: int, type: int, status: int, code: string, name: string, content: string,
     *     params: list<string|null>|null, remark: ?string, apiTemplateId: string, channelId: int, channelCode: string,
     *     createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'type' => $this->type,
            'status' => $this->status,
            'code' => $this->code,
            'name' => $this->name,
            'content' => $this->content,
            'params' => NotifyJson::decodeParams($this->params),
            'remark' => $this->remark,
            'apiTemplateId' => $this->apiTemplateId,
            'channelId' => $this->channelId,
            'channelCode' => $this->channelCode,
            'createTime' => $this->createTime,
        ];
    }

    /**
     * SmsTemplateSimpleRespVO。
     *
     * @return array{id: int, name: string, code: string}
     */
    public function toSimpleRespVO(): array
    {
        NotifyJson::decodeParams($this->params); // 不输出，但 Java 查出整行时就会解析，坏数据按系统异常

        return ['id' => $this->id, 'name' => $this->name, 'code' => $this->code];
    }
}
