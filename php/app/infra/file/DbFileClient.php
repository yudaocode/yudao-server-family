<?php

declare(strict_types=1);

namespace app\infra\file;

use think\db\ConnectionInterface;

/**
 * Java DBFileClient：内容存 infra_file_content，同一路径可以有多行（不去重），读取取编号最大的一行。
 */
final readonly class DbFileClient implements FileClient
{
    use NoPresign;

    public function __construct(
        private int $configId,
        private ?string $domain,
        private FileContentRepository $contents,
        private ConnectionInterface $conn,
    ) {}

    /**
     * 用调用方事务的连接读写：内容与文件记录在同一个库，一起提交或回滚（FileService 的删除）。
     */
    public function withConnection(ConnectionInterface $conn): self
    {
        return new self($this->configId, $this->domain, $this->contents, $conn);
    }

    public function id(): int
    {
        return $this->configId;
    }

    /**
     * DBFileClient#upload：插入一行内容，返回访问 URL。
     */
    public function upload(string $content, string $path, string $type, ?int $operator): string
    {
        $this->contents->insert($this->conn, $this->configId, $path, $content, $operator);

        return FileUrls::format($this->domain, $this->configId, $path);
    }

    public function delete(string $path): void
    {
        $this->contents->deleteByConfigIdAndPath($this->conn, $this->configId, $path);
    }

    /**
     * DBFileClient#getStream：读出字节后包装成流。
     */
    public function open(string $path): mixed
    {
        $content = $this->contents->selectLatestContent($this->conn, $this->configId, $path);
        if ($content === null) {
            return null;
        }
        $stream = fopen('php://temp', 'w+b');
        if ($stream === false) {
            throw new \RuntimeException('无法创建内存流');
        }
        fwrite($stream, $content);
        rewind($stream);

        return $stream;
    }
}
