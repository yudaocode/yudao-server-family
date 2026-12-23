<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\db\Db;
use app\system\notify\NotifyJson;

/**
 * system_mail_template 的一行（Java MailTemplateDO，表不带租户）。params 列是参数名的 JSON 数组（JacksonTypeHandler），
 * 读取时才解析，解析失败让读到该行的接口按系统异常。
 */
final readonly class MailTemplateDO
{
    public function __construct(
        public int $id,
        public string $name,
        public string $code,
        public int $accountId,
        public ?string $nickname,
        public string $title,
        public string $content,
        public ?string $params,
        public int $status,
        public ?string $remark,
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
            (string) $row['code'],
            (int) $row['account_id'],
            $row['nickname'] === null ? null : (string) $row['nickname'],
            (string) $row['title'],
            (string) $row['content'],
            $row['params'] === null ? null : (string) $row['params'],
            (int) $row['status'],
            $row['remark'] === null ? null : (string) $row['remark'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * MailTemplateRespVO。
     *
     * @return array{
     *     id: int, name: string, code: string, accountId: int, nickname: ?string, title: string, content: string,
     *     params: list<string|null>|null, status: int, remark: ?string, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'name' => $this->name,
            'code' => $this->code,
            'accountId' => $this->accountId,
            'nickname' => $this->nickname,
            'title' => $this->title,
            'content' => $this->content,
            'params' => NotifyJson::decodeParams($this->params),
            'status' => $this->status,
            'remark' => $this->remark,
            'createTime' => $this->createTime,
        ];
    }

    /**
     * MailTemplateSimpleRespVO。
     *
     * @return array{id: int, name: string, code: string}
     */
    public function toSimpleRespVO(): array
    {
        NotifyJson::decodeParams($this->params); // 不输出，但 Java 查出整行时就会解析，坏数据按系统异常

        return ['id' => $this->id, 'name' => $this->name, 'code' => $this->code];
    }
}
