<?php

declare(strict_types=1);

namespace app\infra\file;

/**
 * 文件存储器（Java FileClient）。PHP 首版只实现 DB、LOCAL 两种（php/AGENTS.md 第 9、12 节），FTP、SFTP、S3 见
 * FileConfigService::clientOf。
 */
interface FileClient
{
    /**
     * 配置编号（FileClient#getId）。
     */
    public function id(): int;

    /**
     * 写入文件，返回访问 URL（FileClient#upload）。operator 是当前登录用户，DB 存储器写 creator、updater 时用。
     */
    public function upload(string $content, string $path, string $type, ?int $operator): string;

    /**
     * 删除文件（FileClient#delete），不存在时不报错。
     */
    public function delete(string $path): void;

    /**
     * 打开文件内容（FileClient#getStream），不存在时返回 null；返回的流由调用方关闭。
     *
     * @return resource|null
     */
    public function open(string $path): mixed;
}
