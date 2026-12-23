<?php

declare(strict_types=1);

namespace app\infra\file\client;

use app\infra\file\FileUrls;
use League\Flysystem\Config;
use League\Flysystem\Ftp\FtpAdapter;
use League\Flysystem\Ftp\FtpConnectionOptions;
use League\Flysystem\UnableToCreateDirectory;
use League\Flysystem\UnableToDeleteFile;
use League\Flysystem\UnableToWriteFile;

/**
 * Java FtpFileClient：文件写在 `basePath/path`，经 Flysystem 的 FTP 适配器（ext-ftp）读写。
 *
 * 每次操作新建一条连接（连接、登录、操作、断开），不复用：每次请求本来就按配置新建客户端，没有可共享的长期对象（Java
 * 的共享连接要靠 synchronized 与断线重连，同 Go）。连接模式按 hutool FtpMode.valueOf 精确匹配：Passive 为被动模式，
 * Active 为主动模式（PORT，同 Java），其它值按系统异常。被动模式不用服务器 PASV 应答里的地址，数据连接连控制连接的
 * 主机（同 Go；服务器在 NAT 之后时应答里的地址常常不可达）。传输按二进制，控制连接不发送 `OPTS UTF8 ON`（同 Java）。
 *
 * 与 Java 的差异（php/AGENTS.md 第 13 节）：Java 连接超时 3 秒、每次读写 10 秒；ext-ftp 只有一个超时，都是 10 秒。
 */
final readonly class FtpFileClient implements FileClient
{
    use NoPresign;

    private const int TIMEOUT_SECONDS = 10;

    private bool $passive;
    private string $host;
    private int $port;
    private string $username;
    private string $password;
    private string $basePath;
    private ?string $domain;

    /**
     * FtpFileClient#doInit：mode 为 null 时 Java FtpMode.valueOf(null) 抛 NPE；host、port 等为 null（库里的历史值）时
     * hutool 构造连接失败，都按系统异常。
     */
    public function __construct(
        private int $configId,
        FileClientConfig $config,
    ) {
        $mode = $config->string('mode');
        $this->passive = match ($mode) {
            'Passive' => true,
            'Active' => false,
            null => throw new \RuntimeException('Name is null'),
            default => throw new \RuntimeException('No enum constant cn.hutool.extra.ftp.FtpMode.' . $mode),
        };
        $host = $config->string('host');
        $port = $config->int('port');
        $username = $config->string('username');
        $password = $config->string('password');
        $basePath = $config->string('basePath');
        if ($host === null || $port === null || $username === null || $password === null || $basePath === null) {
            throw new \RuntimeException('文件配置 ' . $configId . ' 的 FTP 连接参数不完整');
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
     * FtpFileClient#upload：逐级建目录（已存在时进入），再按文件名写入，同名文件覆盖。并发上传同时建同一目录时，Flysystem
     * 建目录失败即报错（hutool 以随后能否进入为准），这时目录已由另一方建好，再写一次。
     */
    public function upload(string $content, string $path, string $type, ?int $operator): string
    {
        $this->run(function (FtpAdapter $adapter, string $location) use ($content): void {
            try {
                $adapter->write($location, $content, new Config());
            } catch (UnableToWriteFile $e) {
                if (!$e->getPrevious() instanceof UnableToCreateDirectory) {
                    throw $e;
                }
                $adapter->write($location, $content, new Config());
            }
        }, $path);

        return FileUrls::format($this->domain, $this->configId, $path);
    }

    /**
     * FtpFileClient#delete（hutool Ftp#delFile）：进不去所在目录时抛异常；文件不存在或服务器拒绝删除时，Java 不看返回值，
     * 都按成功。
     */
    public function delete(string $path): void
    {
        $this->run(static function (FtpAdapter $adapter, string $location): void {
            if (!$adapter->directoryExists(dirname($location))) {
                throw new \RuntimeException('进入 FTP 目录失败');
            }
            try {
                $adapter->delete($location);
            } catch (UnableToDeleteFile) {
                // 同 Java，服务器拒绝删除时不报错
            }
        }, $path);
    }

    /**
     * FtpFileClient#getStream：目录或文件不存在（SIZE 应答失败，目录同样失败）返回 null，下载接口按 404；其它失败按系统
     * 异常。内容读入临时流后断开连接。
     */
    public function open(string $path): mixed
    {
        return $this->run(
            static fn(FtpAdapter $adapter, string $location) => $adapter->fileExists($location) ? $adapter->readStream($location) : null,
            $path,
        );
    }

    /**
     * FtpFileClient#getFilePath（`basePath/path`）：绝对路径的 basePath 以根目录为 Flysystem 的 root，相对路径以登录后的
     * 当前目录为 root（hutool 同样按登录目录解析）。
     *
     * @template T
     * @param \Closure(FtpAdapter, string): T $operation
     * @return T
     */
    private function run(\Closure $operation, string $path): mixed
    {
        $absolute = str_starts_with($this->basePath, '/');
        $adapter = new FtpAdapter(FtpConnectionOptions::fromArray([
            'host' => $this->host,
            'port' => $this->port,
            'username' => $this->username,
            'password' => $this->password,
            'root' => $absolute ? '/' : '',
            'timeout' => self::TIMEOUT_SECONDS,
            'passive' => $this->passive,
            'ignorePassiveAddress' => true,
            'transferMode' => \FTP_BINARY,
        ]));
        try {
            return $operation($adapter, ($absolute ? ltrim($this->basePath, '/') : $this->basePath) . '/' . $path);
        } finally {
            $adapter->disconnect();
        }
    }
}
