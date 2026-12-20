<?php

declare(strict_types=1);

namespace app\infra\file\client;

use app\infra\file\FileConfigService;

/**
 * 文件存储器（Java FileClient）：DB、LOCAL、FTP、SFTP、S3，由 FileConfigService::clientOf 按配置构造。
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
     * 打开文件内容（FileClient#getStream），不存在时返回 null（S3、SFTP 同 Java 抛异常，按系统异常）；返回的流由调用方
     * 关闭。
     *
     * @return resource|null
     */
    public function open(string $path): mixed;

    /**
     * 前端直传的预签名上传地址（FileClient#presignPutUrl）。只有 S3 支持，其它存储器同 AbstractFileClient 抛
     * UnsupportedOperationException（按系统异常）。
     */
    public function presignPutUrl(string $path): string;

    /**
     * 访问地址（FileClient#presignGetUrl）：url 是完整地址或对象路径，expirationSeconds 为 null 时取默认有效期。只有 S3
     * 支持，其它存储器同上抛异常。
     */
    public function presignGetUrl(string $url, ?int $expirationSeconds): string;
}
