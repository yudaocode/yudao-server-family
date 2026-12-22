<?php

declare(strict_types=1);

namespace app\system\notice;

use app\framework\db\Db;

/**
 * system_notice 的一行（Java NoticeDO，继承 BaseDO，按租户隔离）。创建时要求 content 非空，status 有默认值 0。
 */
final readonly class NoticeDO
{
    public function __construct(
        public int $id,
        public string $title,
        public int $type,
        public ?string $content,
        public ?int $status,
        public ?\DateTimeImmutable $createTime,
        public ?\DateTimeImmutable $updateTime,
        public ?string $creator,
        public ?string $updater,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (string) $row['title'],
            (int) $row['type'],
            $row['content'] === null ? null : (string) $row['content'],
            $row['status'] === null ? null : (int) $row['status'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
            Db::parseTime($row['update_time'] === null ? null : (string) $row['update_time'], $zone),
            $row['creator'] === null ? null : (string) $row['creator'],
            $row['updater'] === null ? null : (string) $row['updater'],
        );
    }

    /**
     * NoticeRespVO。
     *
     * @return array{
     *     id: int, title: string, type: int, content: ?string, status: ?int, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'title' => $this->title,
            'type' => $this->type,
            'content' => $this->content,
            'status' => $this->status,
            'createTime' => $this->createTime,
        ];
    }

    /**
     * 推送的公告：NoticeDO 经 Spring ObjectMapper 序列化，Jackson 先输出父类 BaseDO 的字段（属性顺序同 Go，经
     * Java 实跑核对）。查到的行都未删除，deleted 恒为 false。
     *
     * @return array<string, mixed>
     */
    public function toPushContent(): array
    {
        return [
            'createTime' => $this->createTime,
            'updateTime' => $this->updateTime,
            'creator' => $this->creator,
            'updater' => $this->updater,
            'deleted' => false,
            'id' => $this->id,
            'title' => $this->title,
            'type' => $this->type,
            'content' => $this->content,
            'status' => $this->status,
        ];
    }
}
