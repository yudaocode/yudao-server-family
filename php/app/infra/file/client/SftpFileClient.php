<?php

declare(strict_types=1);

namespace app\infra\file\client;

use app\infra\file\FileUrls;
use League\Flysystem\Config;
use League\Flysystem\PhpseclibV3\SftpAdapter;
use League\Flysystem\PhpseclibV3\SftpConnectionProvider;

/**
 * Java SftpFileClient：文件写在 `basePath/path`，经 Flysystem 的 SFTP 适配器（phpseclib 3）读写。
 *
 * 每次操作新建一条 SSH 连接（连接、认证、操作、断开），不复用，同 Go。只用密码认证（phpseclib 在密码方式被拒时改用
 * 键盘交互、以密码作答，同 JSch 的 UserInfo），不校验服务器的主机指纹（与 Java 一致：hutool JschUtil 把
 * StrictHostKeyChecking 设为 no，中间人可以冒充服务器）。连接失败不重试（Flysystem 默认重试 4 次）。
 *
 * 与 Java 的差异（php/AGENTS.md 第 13 节）：
 * - 超时：Java 连接 3 秒、每次读写 10 秒；phpseclib 连接与每次等待应答都是 10 秒。
 * - 删除幂等（php/AGENTS.md 第 9 节）：文件不存在时成功（Java 的 rm 抛异常）；路径是目录时报错，不递归删除。
 */
final readonly class SftpFileClient implements FileClient
{
    use NoPresign;

    private const int TIMEOUT_SECONDS = 10;

    private string $host;
    private int $port;
    private string $username;
    private string $password;
    private string $basePath;
    private ?string $domain;

    /**
     * host、port 等为 null（库里的历史值）时 Java 建连接失败，按系统异常。
     */
    public function __construct(
        private int $configId,
        FileClientConfig $config,
    ) {
        $host = $config->string('host');
        $port = $config->int('port');
        $username = $config->string('username');
        $password = $config->string('password');
        $basePath = $config->string('basePath');
        if ($host === null || $port === null || $username === null || $password === null || $basePath === null) {
            throw new \RuntimeException('文件配置 ' . $configId . ' 的 SFTP 连接参数不完整');
        }
        $this->host = $host;
        $this->port = $port;
        $this->username = $username;
        $this->password = $password;
        $this->basePath = $basePath;
        $this->domain = $config->string('domain');
    }

    public function id(): int
    {
        return $this->configId;
    }

    /**
     * SftpFileClient#upload：先建父目录（已存在或并发建好都可以），再写入，同名文件覆盖。
     */
    public function upload(string $content, string $path, string $type, ?int $operator): string
    {
        $this->run(static fn(SftpAdapter $adapter) => $adapter->write($path, $content, new Config()));

        return FileUrls::format($this->domain, $this->configId, $path);
    }

    /**
     * SftpFileClient#delete：phpseclib 的 delete 默认递归删除目录，先确认不是目录（同 Java rm 对目录报错）。
     */
    public function delete(string $path): void
    {
        $this->run(static function (SftpAdapter $adapter) use ($path): void {
            if ($adapter->directoryExists($path)) {
                throw new \RuntimeException('删除文件失败：路径是目录');
            }
            // JSch ChannelSftp#rm 在文件缺失时抛 SftpException（No such file），Flysystem 的 delete 却当作成功：先查存在
            if (!$adapter->fileExists($path)) {
                throw new \RuntimeException('删除文件失败：文件不存在');
            }
            $adapter->delete($path);
        });
    }

    /**
     * SftpFileClient#getStream：文件不存在或是目录时 JSch 抛异常（Java 不返回 null），这里同样抛异常，下载接口按系统
     * 异常，不是 404。内容读入临时流后断开连接。
     *
     * @return resource
     */
    public function open(string $path): mixed
    {
        return $this->run(static fn(SftpAdapter $adapter) => $adapter->readStream($path));
    }

    /**
     * @template T
     * @param \Closure(SftpAdapter): T $operation
     * @return T
     */
    private function run(\Closure $operation): mixed
    {
        $connections = new SftpConnectionProvider(
            host: $this->host,
            username: $this->username,
            password: $this->password,
            port: $this->port,
            timeout: self::TIMEOUT_SECONDS,
            maxTries: 0,
        );
        try {
            return $operation(new SftpAdapter($connections, $this->basePath));
        } finally {
            $connections->disconnect();
        }
    }
}
