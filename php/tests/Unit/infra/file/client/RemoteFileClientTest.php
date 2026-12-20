<?php

declare(strict_types=1);

namespace tests\Unit\infra\file\client;

use app\framework\web\HttpUtils;
use app\infra\enums\FileStorage;
use app\infra\file\client\FileClientConfig;
use app\infra\file\client\FtpFileClient;
use app\infra\file\client\LocalFileClient;
use app\infra\file\client\S3FileClient;
use app\infra\file\client\SftpFileClient;
use PHPUnit\Framework\TestCase;

/**
 * S3、FTP、SFTP 存储器的本地部分（不访问网络）：S3 的区域、域名与 endpoint 推导（Java S3FileClient#doInit，与 Go 的
 * s3_test.go 同一组用例）、公开地址与预签名地址；FTP 连接模式；非 S3 存储器不支持预签名。读写由 E2E 的
 * `--file-storage` 对真实 MinIO、SFTP、FTP 容器验证。
 */
final class RemoteFileClientTest extends TestCase
{
    public function testResolveRegion(): void
    {
        $cases = [
            ['配置的区域优先', 'eu-west-1', 'https://s3.us-west-2.amazonaws.com', 'eu-west-1'],
            ['空 endpoint', '', '', 'us-east-1'],
            ['MinIO', '', 'http://127.0.0.1:9000', 'us-east-1'],
            ['AWS 带区域', '', 'https://s3.us-west-2.amazonaws.com', 'us-west-2'],
            ['AWS 无协议头', '', 's3.ap-southeast-1.amazonaws.com', 'ap-southeast-1'],
            ['AWS 双栈', '', 'https://s3.dualstack.us-west-2.amazonaws.com', 'dualstack.us-west-2'],
            ['AWS accelerate 区域段', '', 'https://s3.accelerate.amazonaws.com', 'us-east-1'],
            ['AWS 全局域名（同 Java 抛 StringIndexOutOfBounds）', '', 'https://s3.amazonaws.com', 'error'],
            ['AWS s3-accelerate', '', 'https://s3-accelerate.amazonaws.com', 'us-east-1'],
            ['AWS 其它前缀', '', 'https://bucket.s3.us-west-2.amazonaws.com', 'us-east-1'],
            ['阿里云', '', 'https://oss-cn-beijing.aliyuncs.com', 'cn-beijing'],
            ['阿里云无协议头', '', 'oss-cn-hangzhou.aliyuncs.com', 'cn-hangzhou'],
            ['阿里云内网', '', 'oss-cn-beijing-internal.aliyuncs.com', 'cn-beijing-internal'],
            ['阿里云空区域段（Java substring 得空串，取默认值）', '', 'oss-.aliyuncs.com', 'us-east-1'],
            ['阿里云只有 oss- 前缀、后面不是区域段', '', 'oss-x.aliyuncs.com.cn', 'x'],
            ['阿里云不以 oss- 开头', '', 'https://bucket.oss-cn-beijing.aliyuncs.com', 'us-east-1'],
            ['腾讯云', '', 'https://cos.ap-shanghai.myqcloud.com', 'ap-shanghai'],
            ['腾讯云全局域名（同 Java 抛异常）', '', 'https://cos.myqcloud.com', 'error'],
            ['七牛云', '', 'https://s3.cn-east-1.qiniucs.com', 'us-east-1'],
            ['RustFS', '', 'http://localhost:9000', 'us-east-1'],
            ['协议头大写', '', 'HTTPS://oss-cn-shanghai.aliyuncs.com', 'cn-shanghai'],
        ];
        foreach ($cases as [$name, $region, $endpoint, $want]) {
            try {
                $got = S3FileClient::resolveRegion($region, $endpoint);
            } catch (\RuntimeException) {
                $got = 'error';
            }
            self::assertSame($want, $got, $name);
        }
    }

    public function testDomainAndEndpoints(): void
    {
        // [名称, endpoint, domain, bucket, 路径风格, 期望 domain, 期望 endpoint, 期望 presigner endpoint]
        $cases = [
            ['MinIO 路径风格', 'http://127.0.0.1:9000', '', 'b', true,
                'http://127.0.0.1:9000/b', 'http://127.0.0.1:9000', 'http://127.0.0.1:9000'],
            ['MinIO 自定义域名带桶', 'http://127.0.0.1:9000', 'https://files.example.com/b', 'b', true,
                'https://files.example.com/b', 'http://127.0.0.1:9000', 'https://files.example.com'],
            ['阿里云虚拟主机风格', 'oss-cn-beijing.aliyuncs.com', '', 'b', false,
                'https://b.oss-cn-beijing.aliyuncs.com', 'https://oss-cn-beijing.aliyuncs.com', 'https://oss-cn-beijing.aliyuncs.com'],
            ['阿里云自定义域名只用于访问', 'https://oss-cn-beijing.aliyuncs.com', 'https://cdn.example.com', 'b', false,
                'https://cdn.example.com', 'https://oss-cn-beijing.aliyuncs.com', 'https://oss-cn-beijing.aliyuncs.com'],
            ['七牛云自定义域名', 's3.cn-east-1.qiniucs.com', 'https://cdn.example.com', 'b', true,
                'https://cdn.example.com', 'https://s3.cn-east-1.qiniucs.com', 'https://s3.cn-east-1.qiniucs.com'],
            ['腾讯云虚拟主机风格', 'cos.ap-shanghai.myqcloud.com', '', 'b-1250000000', false,
                'https://b-1250000000.cos.ap-shanghai.myqcloud.com', 'https://cos.ap-shanghai.myqcloud.com',
                'https://cos.ap-shanghai.myqcloud.com'],
            ['路径风格但 domain 不以桶结尾', 'http://127.0.0.1:9000', 'https://files.example.com', 'b', true,
                'https://files.example.com', 'http://127.0.0.1:9000', 'https://files.example.com'],
            ['虚拟主机风格但 domain 不含桶', 'https://s3.us-west-2.amazonaws.com', 'https://cdn.example.com', 'b', false,
                'https://cdn.example.com', 'https://s3.us-west-2.amazonaws.com', 'https://cdn.example.com'],
        ];
        foreach ($cases as [$name, $endpoint, $domain, $bucket, $pathStyle, $wantDomain, $wantEndpoint, $wantSigner]) {
            $full = $domain === '' ? S3FileClient::buildDomain($endpoint, $bucket) : $domain;
            self::assertSame(
                [$wantDomain, $wantEndpoint, $wantSigner],
                [$full, S3FileClient::buildEndpoint($endpoint), S3FileClient::buildPresignerEndpoint($endpoint, $full, $bucket, $pathStyle)],
                $name,
            );
        }
    }

    public function testPublicUrl(): void
    {
        $client = self::s3('http://127.0.0.1:9000', '', 'pub', true, true);
        self::assertSame(['http://127.0.0.1:9000/pub', 'http://127.0.0.1:9000/pub'], [$client->domain, $client->presignDomain]);
        $want = 'http://127.0.0.1:9000/pub/20261206/%E4%B8%AD%E6%96%87%20a+b%25.png';
        self::assertSame($want, $client->presignGetUrl('20261206/中文 a+b%.png', null));
        // 完整地址（domain 开头）解码还原对象名后重新拼接，往返不变
        self::assertSame($want, $client->presignGetUrl($want . '?x=1#frag', null));
        // 库里 enablePublicAccess 为 null 的老配置按公开访问（Java `!BooleanUtil.isFalse`）
        $legacy = new S3FileClient(1, FileClientConfig::fromMap(FileStorage::S3, (object) [
            'endpoint' => 'http://127.0.0.1:9000', 'bucket' => 'bbb', 'accessKey' => 'a', 'accessSecret' => 's',
            'enablePathStyleAccess' => true,
        ]));
        self::assertTrue($legacy->public);
        self::assertSame('http://127.0.0.1:9000/bbb/a.png', $legacy->presignGetUrl('a.png', null));
    }

    public function testPrivatePresignedUrls(): void
    {
        $client = self::s3('http://127.0.0.1:9000', '', 'priv', true, false);
        $url = $client->presignGetUrl('20261206/中文 a.png', null);
        $parts = parse_url($url);
        self::assertIsArray($parts);
        self::assertSame(
            ['http', '127.0.0.1', 9000, '/priv/20261206/%E4%B8%AD%E6%96%87%20a.png'],
            [$parts['scheme'] ?? null, $parts['host'] ?? null, $parts['port'] ?? null, $parts['path'] ?? null],
        );
        parse_str($parts['query'] ?? '', $query);
        self::assertSame('86400', $query['X-Amz-Expires'] ?? null);
        self::assertSame('AWS4-HMAC-SHA256', $query['X-Amz-Algorithm'] ?? null);
        $credential = $query['X-Amz-Credential'] ?? null;
        self::assertIsString($credential);
        self::assertStringStartsWith('AKIDTEST/', $credential);
        self::assertStringEndsWith('/us-east-1/s3/aws4_request', $credential);
        self::assertArrayNotHasKey('response-content-disposition', $query);
        // 已签发的预签名地址（presignDomain 开头）还原对象名后重新签名，可以指定有效期
        $again = $client->presignGetUrl($url, 60);
        self::assertSame(parse_url($url, PHP_URL_PATH), parse_url($again, PHP_URL_PATH));
        parse_str((string) parse_url($again, PHP_URL_QUERY), $againQuery);
        self::assertSame('60', $againQuery['X-Amz-Expires'] ?? null);
        // 可携带脚本的类型按附件下载
        parse_str((string) parse_url($client->presignGetUrl('a.svg', null), PHP_URL_QUERY), $svg);
        self::assertSame('attachment', $svg['response-content-disposition'] ?? null);
        // PUT 预签名不带内容类型等附加参数
        $put = $client->presignPutUrl('20261206/a.png');
        self::assertSame('/priv/20261206/a.png', parse_url($put, PHP_URL_PATH));
        parse_str((string) parse_url($put, PHP_URL_QUERY), $putQuery);
        self::assertSame('86400', $putQuery['X-Amz-Expires'] ?? null);
        self::assertSame('host', $putQuery['X-Amz-SignedHeaders'] ?? null);
    }

    public function testVirtualHostAndCustomDomain(): void
    {
        $client = self::s3('cos.ap-shanghai.myqcloud.com', '', 'b-1250000000', false, false);
        self::assertSame('https://b-1250000000.cos.ap-shanghai.myqcloud.com', $client->domain);
        self::assertSame('https://b-1250000000.cos.ap-shanghai.myqcloud.com', $client->presignDomain);
        $url = $client->presignGetUrl('a.png', null);
        self::assertStringStartsWith('https://b-1250000000.cos.ap-shanghai.myqcloud.com/a.png?', $url);
        self::assertStringContainsString('%2Fap-shanghai%2Fs3%2Faws4_request', $url);
        // 阿里云的自定义域名只用于公开访问，签名用服务商的 endpoint
        $aliyun = self::s3('oss-cn-beijing.aliyuncs.com', 'https://cdn.example.com', 'bkt1', false, true);
        self::assertSame('https://cdn.example.com/x/a.png', $aliyun->presignGetUrl('x/a.png', null));
        self::assertSame('https://bkt1.oss-cn-beijing.aliyuncs.com', $aliyun->presignDomain);
    }

    public function testInvalidS3ConfigFails(): void
    {
        $this->expectException(\RuntimeException::class);
        self::s3('https://s3.amazonaws.com', '', 'b', true, false);
    }

    public function testFtpModes(): void
    {
        $config = static fn(?string $mode): FileClientConfig => FileClientConfig::fromMap(FileStorage::FTP, (object) [
            'basePath' => '/ftp', 'domain' => 'http://a.example', 'host' => 'ftp.example', 'port' => 21, 'username' => 'u',
            'password' => 'p', 'mode' => $mode,
        ]);
        self::assertSame(3, (new FtpFileClient(3, $config('Passive')))->id());
        self::assertSame(4, (new FtpFileClient(4, $config('Active')))->id());
        foreach (['passive' => 'No enum constant cn.hutool.extra.ftp.FtpMode.passive', 'Bogus' => 'No enum constant cn.hutool.extra.ftp.FtpMode.Bogus'] as $mode => $message) {
            try {
                new FtpFileClient(5, $config($mode));
                self::fail($mode);
            } catch (\RuntimeException $e) {
                self::assertSame($message, $e->getMessage());
            }
        }
        $this->expectExceptionMessage('Name is null');
        new FtpFileClient(6, $config(null));
    }

    public function testPresignNotSupportedOutsideS3(): void
    {
        $sftp = new SftpFileClient(1, FileClientConfig::fromMap(FileStorage::SFTP, (object) [
            'basePath' => '/upload', 'domain' => 'http://a.example', 'host' => 'sftp.example', 'port' => 22, 'username' => 'u',
            'password' => 'p',
        ]));
        $local = new LocalFileClient(2, '/tmp/x', 'http://a.example');
        foreach ([$sftp, $local] as $client) {
            try {
                $client->presignPutUrl('a.png');
                self::fail($client::class);
            } catch (\BadMethodCallException $e) {
                self::assertSame('不支持的操作', $e->getMessage());
            }
        }
        $this->expectException(\BadMethodCallException::class);
        $local->presignGetUrl('a.png', null);
    }

    public function testRemoveUrlPathQueryAndFragment(): void
    {
        foreach (['' => '', 'a/b' => 'a/b', 'a?x#y' => 'a', 'a#y?x' => 'a', '?x' => '', 'a%3F?b' => 'a%3F'] as $in => $out) {
            self::assertSame($out, HttpUtils::removeUrlPathQueryAndFragment((string) $in));
        }
    }

    private static function s3(string $endpoint, string $domain, string $bucket, bool $pathStyle, bool $public): S3FileClient
    {
        return new S3FileClient(7, FileClientConfig::fromMap(FileStorage::S3, (object) [
            'endpoint' => $endpoint, 'domain' => $domain, 'bucket' => $bucket, 'accessKey' => 'AKIDTEST',
            'accessSecret' => 'secret-test', 'enablePathStyleAccess' => $pathStyle, 'enablePublicAccess' => $public,
            'region' => '',
        ]));
    }
}
