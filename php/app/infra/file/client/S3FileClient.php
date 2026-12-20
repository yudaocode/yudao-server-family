<?php

declare(strict_types=1);

namespace app\infra\file\client;

use app\framework\web\HttpUtils;
use app\infra\file\FileService;
use app\infra\file\filetype\FileTypes;
use Aws\S3\S3Client;
use GuzzleHttp\Psr7\Stream;
use Psr\Http\Message\StreamInterface;

/**
 * Java S3FileClient：基于 S3 协议的存储器（MinIO、RustFS、阿里云、腾讯云、七牛云、华为云等），客户端是 AWS SDK for PHP。
 *
 * Java 每个配置各留一个 S3Client 与 S3Presigner（Guava 缓存）；这里每次取客户端时按配置新建，构造与预签名只在本地
 * 计算、不访问网络。presigner 的 endpoint 与 client 可以不同（阿里云、七牛云的自定义域名只用于访问，签名要用服务商的
 * endpoint），所以是两个 S3Client。读写、删除直接调用 SDK，不经 Flysystem 的 S3 适配器：适配器的写入固定带
 * `x-amz-acl`（Java 不带，关闭了 ACL 的桶会拒绝），读取失败也不区分原因（php/AGENTS.md 第 13 节）。
 *
 * 与 Java 的差异（php/AGENTS.md 第 13 节）：AWS SDK for Java v2 的同步客户端默认连接 2 秒、每次读 30 秒，这里取连接
 * 2 秒、连续 30 秒每秒不足 1 字节即中止（curl 没有逐次读的时限）；重试 3 次（两者默认相同）。请求与响应只在协议要求时
 * 计算校验和、不用分块编码（Java 关闭了 chunkedEncoding），不读取本机的 AWS 配置文件。
 */
final readonly class S3FileClient implements FileClient
{
    /** S3FileClient#EXPIRATION_DEFAULT：预签名地址的默认有效期（秒）。 */
    public const int EXPIRATION_DEFAULT = 86400;

    /** 计算 presignDomain 时本地签名用的对象名（不访问存储）。 */
    private const string PRESIGN_DOMAIN_KEY = 'presign-domain';

    private const string DEFAULT_REGION = 'us-east-1';

    private const string ENDPOINT_QINIU = 'qiniucs.com';
    private const string ENDPOINT_ALIYUN = 'aliyuncs.com';
    private const string ENDPOINT_TENCENT = 'myqcloud.com';

    /** 补全后的访问域名（config.domain，空时按 endpoint 与 bucket 推出）。 */
    public string $domain;

    /** 预签名地址的域名：对任意对象名本地签名一次，去掉对象名与签名参数后剩下的部分，用来识别入库的预签名地址。 */
    public string $presignDomain;

    /** enablePublicAccess 不是 false（null 也算公开，兼容老版本，Java `!BooleanUtil.isFalse`）。 */
    public bool $public;

    private string $bucket;
    private S3Client $client;
    private S3Client $presigner;

    /**
     * S3FileClient#doInit。区域、域名与 endpoint 的推导见各静态方法；区域解析抛 StringIndexOutOfBounds 的配置、
     * accessKey 等为 null 时（库里的历史值）构造失败，按系统异常。
     */
    public function __construct(
        private int $configId,
        FileClientConfig $config,
    ) {
        $endpoint = $config->string('endpoint');
        $bucket = $config->string('bucket');
        $accessKey = $config->string('accessKey');
        $secret = $config->string('accessSecret');
        if ($endpoint === null || $bucket === null || $accessKey === null || $secret === null) {
            throw new \RuntimeException('文件配置 ' . $configId . ' 的 S3 endpoint、bucket 或访问密钥为空');
        }
        $pathStyle = $config->bool('enablePathStyleAccess') === true;
        $region = self::resolveRegion($config->string('region'), $endpoint);
        $domain = $config->string('domain');
        $this->domain = $domain === null || $domain === '' ? self::buildDomain($endpoint, $bucket) : $domain;
        $this->bucket = $bucket;
        $this->public = $config->bool('enablePublicAccess') !== false;
        $credentials = ['key' => $accessKey, 'secret' => $secret];
        $this->client = self::newClient(self::buildEndpoint($endpoint), $region, $credentials, $pathStyle);
        $this->presigner = self::newClient(
            self::buildPresignerEndpoint($endpoint, $this->domain, $bucket, $pathStyle),
            $region,
            $credentials,
            $pathStyle,
        );
        $signed = $this->presignGetObject(self::PRESIGN_DOMAIN_KEY, self::EXPIRATION_DEFAULT, null);
        $this->presignDomain = self::removeSuffix(HttpUtils::removeUrlPathQueryAndFragment($signed), '/' . self::PRESIGN_DOMAIN_KEY);
    }

    public function id(): int
    {
        return $this->configId;
    }

    /**
     * S3FileClient#upload：单次 PutObject，可携带脚本的类型（SVG、HTML、XML 等）加 `Content-Disposition: attachment`，
     * 直链打开时按附件下载；返回 presignGetUrl(path)。
     */
    public function upload(string $content, string $path, string $type, ?int $operator): string
    {
        $params = ['Bucket' => $this->bucket, 'Key' => $path, 'Body' => $content, 'ContentType' => $type,
            'ContentLength' => strlen($content)];
        if (FileTypes::isScriptable($type)) {
            $params['ContentDisposition'] = 'attachment';
        }
        $this->client->putObject($params);

        return $this->presignGetUrl($path, null);
    }

    /**
     * S3FileClient#delete：对象不存在时 S3 同样成功。
     */
    public function delete(string $path): void
    {
        $this->client->deleteObject(['Bucket' => $this->bucket, 'Key' => $path]);
    }

    /**
     * S3FileClient#getStream：对象不存在时 SDK 抛 NoSuchKey（Java 同样抛异常、不返回 null），按系统异常，不是 404。
     * 响应体已由 SDK 完整接收（curl 按 Content-Length 校验长度），见 {@see self::bodyResource()}。
     *
     * @return resource
     */
    public function open(string $path): mixed
    {
        $body = $this->client->getObject(['Bucket' => $this->bucket, 'Key' => $path])['Body'];
        if (!$body instanceof StreamInterface) {
            throw new \RuntimeException('读取 S3 对象失败：响应体不是流');
        }

        return self::bodyResource($body);
    }

    /**
     * 把 SDK 的响应体交给调用方，返回位于开头、可读的 resource，调用方负责 fclose（FileService 在 finally 里关闭）：
     * - 普通的 Guzzle Stream（SDK 默认把响应写进 php://temp）：取出底层 resource 直接交出，不再复制；
     * - 其它流（解码、校验等装饰流，取不出底层 resource）：逐块复制到 php://temp，读失败抛出，写入不足或失败、回到开头
     *   失败都按读取失败抛出，不交出截断的内容。
     * 失败时关闭已打开的临时流与响应体，不泄漏也不交出半成品；成功时响应体的所有权随 resource 交给调用方。
     *
     * @param resource|null $target 复制的目标（测试传入受控的流），null 时新建 php://temp
     * @return resource
     */
    public static function bodyResource(StreamInterface $body, mixed $target = null): mixed
    {
        if ($body instanceof Stream && $target === null) {
            $resource = $body->detach();
            if (is_resource($resource)) {
                // 不可定位的流（未开启的 stream 选项下不会出现）尚未读过，原样交出
                if (stream_get_meta_data($resource)['seekable'] && !rewind($resource)) {
                    fclose($resource);
                    throw new \RuntimeException('读取 S3 对象失败：响应体无法回到开头');
                }

                return $resource;
            }
        }
        $stream = $target ?? fopen('php://temp', 'w+b');
        try {
            if (!is_resource($stream)) {
                throw new \RuntimeException('读取 S3 对象失败：无法创建临时流');
            }
            if ($body->isSeekable()) {
                $body->rewind();
            }
            while (true) {
                $chunk = $body->read(1 << 16);
                if ($chunk === '') {
                    if ($body->eof()) {
                        break;
                    }
                    throw new \RuntimeException('读取 S3 对象失败：响应体读取中断');
                }
                for ($offset = 0, $length = strlen($chunk); $offset < $length; $offset += $written) {
                    $written = fwrite($stream, substr($chunk, $offset));
                    if ($written === false || $written === 0) {
                        throw new \RuntimeException('读取 S3 对象失败：写入临时流失败');
                    }
                }
            }
            if (!rewind($stream)) {
                throw new \RuntimeException('读取 S3 对象失败：临时流无法回到开头');
            }
        } catch (\Throwable $e) {
            if (is_resource($stream)) {
                fclose($stream);
            }
            throw $e;
        } finally {
            $body->close();
        }

        return $stream;
    }

    /**
     * S3FileClient#presignPutUrl：PUT 预签名，24 小时。
     */
    public function presignPutUrl(string $path): string
    {
        $command = $this->presigner->getCommand('PutObject', ['Bucket' => $this->bucket, 'Key' => $path]);

        return (string) $this->presigner->createPresignedRequest($command, '+' . self::EXPIRATION_DEFAULT . ' seconds')->getUri();
    }

    /**
     * S3FileClient#presignGetUrl：domain 或 presignDomain 加 `/` 开头的完整地址去掉域名、查询串与片段后按 URL 路径解码
     * 还原对象名，其它输入按已经是未编码的对象名。公开访问返回 `domain/按段编码的对象名`、不签名；私有访问返回 GET
     * 预签名地址（默认 24 小时），对象名按扩展名是可携带脚本的类型时带 `response-content-disposition=attachment`。
     */
    public function presignGetUrl(string $url, ?int $expirationSeconds): string
    {
        $urlDomain = match (true) {
            str_starts_with($url, $this->domain . '/') => $this->domain,
            str_starts_with($url, $this->presignDomain . '/') => $this->presignDomain,
            default => null,
        };
        $path = $url;
        if ($urlDomain !== null) {
            $path = HttpUtils::decodeUrlPath(HttpUtils::removeUrlPathQueryAndFragment(substr($url, strlen($urlDomain) + 1)));
        }
        if ($this->public) {
            return $this->domain . '/' . HttpUtils::encodeUrlPath($path);
        }
        $disposition = FileTypes::isScriptable(FileTypes::detectByName($path)) ? 'attachment' : null;

        return $this->presignGetObject($path, $expirationSeconds ?? self::EXPIRATION_DEFAULT, $disposition);
    }

    private function presignGetObject(string $key, int $seconds, ?string $disposition): string
    {
        $params = ['Bucket' => $this->bucket, 'Key' => $key];
        if ($disposition !== null) {
            $params['ResponseContentDisposition'] = $disposition;
        }
        $command = $this->presigner->getCommand('GetObject', $params);

        return (string) $this->presigner->createPresignedRequest($command, '+' . $seconds . ' seconds')->getUri();
    }

    /**
     * enablePathStyleAccess 为 true 时路径风格（endpoint/bucket/key），否则虚拟主机风格（bucket.endpoint/key），同 Java
     * 的 S3Configuration#pathStyleAccessEnabled。
     *
     * @param array{key: string, secret: string} $credentials
     */
    private static function newClient(string $endpoint, string $region, array $credentials, bool $pathStyle): S3Client
    {
        return new S3Client([
            'version' => '2006-03-01',
            'region' => $region,
            'endpoint' => $endpoint,
            'use_path_style_endpoint' => $pathStyle,
            'credentials' => $credentials,
            'retries' => 3,
            'request_checksum_calculation' => 'when_required',
            'response_checksum_validation' => 'when_required',
            'use_aws_shared_config_files' => false,
            'http' => [
                'connect_timeout' => 2,
                'curl' => [\CURLOPT_LOW_SPEED_LIMIT => 1, \CURLOPT_LOW_SPEED_TIME => 30],
            ],
        ]);
    }

    /**
     * hutool HttpUtil.isHttp、isHttps：不区分大小写的 `http://`、`https://` 前缀。
     */
    private static function isHttpUrl(string $text): bool
    {
        return stripos($text, 'http://') === 0 || stripos($text, 'https://') === 0;
    }

    /**
     * S3FileClient#buildDomain：endpoint 已带协议（MinIO、RustFS）时为 `endpoint/bucket`，否则为 `https://bucket.endpoint`
     * （阿里云、腾讯云、华为云）。
     */
    public static function buildDomain(string $endpoint, string $bucket): string
    {
        return self::isHttpUrl($endpoint) ? $endpoint . '/' . $bucket : 'https://' . $bucket . '.' . $endpoint;
    }

    /**
     * S3FileClient#buildEndpoint：补全协议头。
     */
    public static function buildEndpoint(string $endpoint): string
    {
        return self::isHttpUrl($endpoint) ? $endpoint : 'https://' . $endpoint;
    }

    /**
     * S3FileClient#buildPresignerEndpoint：阿里云 OSS、七牛云用服务商的 endpoint；其它按（补全后的）domain 去掉桶：路径
     * 风格去掉结尾的 `/bucket`，虚拟主机风格把 `://bucket.` 换成 `://`。
     */
    public static function buildPresignerEndpoint(string $endpoint, string $domain, string $bucket, bool $pathStyle): string
    {
        if (str_contains($endpoint, self::ENDPOINT_ALIYUN) || str_contains($endpoint, self::ENDPOINT_QINIU)) {
            return self::buildEndpoint($endpoint);
        }
        if ($pathStyle) {
            return self::removeSuffix($domain, '/' . $bucket);
        }

        return str_replace('://' . $bucket . '.', '://', $domain);
    }

    /**
     * S3FileClient#resolveRegion：配置的区域 > 从 endpoint 解析的区域 > 默认 us-east-1。host 为 `s3.amazonaws.com`、
     * `cos.myqcloud.com` 时 Java 的 substring 起点大于终点抛 StringIndexOutOfBoundsException、客户端建不出来，这里同样
     * 抛异常；`oss-.aliyuncs.com` 起点等于终点，得到空串后取默认值。
     */
    public static function resolveRegion(?string $region, ?string $endpoint): string
    {
        if ($region !== null && $region !== '') {
            return $region;
        }
        if ($endpoint === null || $endpoint === '') {
            return self::DEFAULT_REGION;
        }
        $host = $endpoint;
        if (self::isHttpUrl($endpoint)) {
            $parsed = parse_url($endpoint);
            $host = is_array($parsed) && isset($parsed['host']) ? $parsed['host'] : '';
        }
        if ($host === '') {
            return self::DEFAULT_REGION;
        }
        if (str_contains($host, 'amazonaws.com')) {
            if (str_starts_with($host, 's3.') && str_contains($host, '.amazonaws.com')) {
                $part = self::between($host, 3, '.amazonaws.com');
                if ($part !== '' && $part !== 'accelerate') {
                    return $part;
                }
            }

            return self::DEFAULT_REGION;
        }
        foreach ([[self::ENDPOINT_ALIYUN, 'oss-'], [self::ENDPOINT_TENCENT, 'cos.']] as [$provider, $prefix]) {
            if (str_contains($host, $provider) && str_starts_with($host, $prefix) && str_contains($host, '.' . $provider)) {
                $part = self::between($host, strlen($prefix), '.' . $provider);
                if ($part !== '') {
                    return $part;
                }
            }
        }

        return self::DEFAULT_REGION;
    }

    /**
     * Java `host.substring(begin, host.indexOf(marker))`（调用方已确认含 marker）：起点在终点之后时同 Java 抛异常。
     */
    private static function between(string $host, int $begin, string $marker): string
    {
        $end = (int) strpos($host, $marker);
        if ($begin > $end) {
            throw new \RuntimeException('StringIndexOutOfBoundsException: begin ' . $begin . ', end ' . $end . ', length ' . strlen($host));
        }

        return substr($host, $begin, $end - $begin);
    }

    private static function removeSuffix(string $text, string $suffix): string
    {
        return $suffix !== '' && str_ends_with($text, $suffix) ? substr($text, 0, -strlen($suffix)) : $text;
    }
}
