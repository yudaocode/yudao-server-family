<?php

declare(strict_types=1);

namespace tests\Unit\infra\file\client;

use app\framework\common\exception\ServiceException;
use app\framework\web\json\JsonBody;
use app\infra\file\client\FileClientConfig;
use app\infra\file\FileConfigDO;
use app\infra\file\FileConfigSaveReqVO;
use app\infra\file\FileConfigService;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/**
 * 文件配置的转换、存储解析与校验。期望来自 Java 实跑（JDK 17.0.17、hutool 5.8.48、Jackson 2.21.4，同 Go
 * go/internal/infra/file/testdata，复制到 tests/fixtures/infra/file/）。
 */
final class FileClientConfigTest extends TestCase
{
    private const string FIXTURES = __DIR__ . '/../../../../fixtures/infra/file/';

    /**
     * config_probe.jsonl：`[种类, 输入, 期望]`，种类 `toBean:存储器`（请求里的 config 转成配置类后按 Jackson 写出）或
     * `parseDb`（库里的 config 读出后写出）；期望 `ERR 异常类名` 表示 Java 抛异常（系统异常）。
     *
     * @return iterable<string, array{string, string, string}>
     */
    public static function javaProbe(): iterable
    {
        $lines = file(self::FIXTURES . 'config_probe.jsonl', FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        self::assertIsArray($lines);
        self::assertCount(73, $lines);
        foreach ($lines as $index => $line) {
            $case = json_decode($line, true, 512, JSON_THROW_ON_ERROR);
            self::assertIsArray($case);
            [$kind, $input, $expected] = $case;
            self::assertIsString($kind);
            self::assertIsString($input);
            self::assertIsString($expected);
            yield ($index + 1) . ' ' . $kind . ' ' . $input => [$kind, $input, $expected];
        }
    }

    #[DataProvider('javaProbe')]
    public function testMatchesJavaProbe(string $kind, string $input, string $expected): void
    {
        $convert = static function () use ($kind, $input): FileClientConfig {
            if ($kind === 'parseDb') {
                return FileClientConfig::fromStored($input);
            }

            return FileClientConfig::fromMap((int) substr($kind, strlen('toBean:')), JsonBody::decode('application/json', $input));
        };
        if (str_starts_with($expected, 'ERR ')) {
            try {
                $convert();
                self::fail('Java 抛 ' . substr($expected, 4) . '，这里应当失败');
            } catch (ServiceException $e) {
                self::fail('应按系统异常，得到业务异常 ' . $e->errorMsg);
            } catch (\RuntimeException) {
                $this->addToAssertionCount(1);
            }

            return;
        }
        self::assertSame($expected, $convert()->toJson());
    }

    /**
     * config_number_probe.tsv：字符串字段收到 JSON 数字时的结果（Jackson 读成 Map 再写回，hutool 读成配置类）。
     */
    public function testNumberToStringMatchesJava(): void
    {
        $lines = file(self::FIXTURES . 'config_number_probe.tsv', FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        self::assertIsArray($lines);
        self::assertCount(39, $lines);
        foreach ($lines as $line) {
            [$input, $expected] = explode("\t", $line, 2);
            $config = FileClientConfig::fromMap(1, JsonBody::decode('application/json', '{"domain":' . $input . '}'));
            self::assertSame($expected, $config->string('domain'), $input);
        }
    }

    /**
     * @return iterable<string, array{int, string, string}>
     */
    public static function violations(): iterable
    {
        yield 'db 缺 domain' => [1, '{}', 'domain 不能为空'];
        yield 'db 空 domain' => [1, '{"domain":""}', 'domain 不能为空'];
        yield 'db 非 URL' => [1, '{"domain":"127.0.0.1:48080"}', 'domain 必须是 URL 格式'];
        yield 'db 通过' => [1, '{"domain":"http://127.0.0.1:48080"}', ''];
        yield 'local 缺 basePath' => [10, '{"domain":"http://a"}', '基础路径不能为空'];
        yield 'local 通过' => [10, '{"basePath":"/tmp","domain":"http://a"}', ''];
        yield 'ftp 缺 port' => [11, '{"basePath":"/","domain":"http://a","host":"h","username":"u","password":"p","mode":"Passive"}', 'port 不能为空'];
        yield 'ftp 缺 mode' => [11, '{"basePath":"/","domain":"http://a","host":"h","port":21,"username":"u","password":"p"}', '连接模式不能为空'];
        yield 'sftp 缺 password' => [12, '{"basePath":"/","domain":"http://a","host":"h","port":22,"username":"u"}', '密码不能为空'];
        yield 'sftp 空 host' => [12, '{"basePath":"/","domain":"http://a","host":"","port":22,"username":"u","password":"p"}', 'host 不能为空'];
        yield 'ftp 空串 port 为 null' => [11, '{"basePath":"/","domain":"http://a","host":"h","port":" ","username":"u","password":"p","mode":"x"}', 'port 不能为空'];
        yield 's3 缺 endpoint' => [20, '{"bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":false,"enablePublicAccess":true}', 'endpoint 不能为空'];
        yield 's3 空串只查 null' => [20, '{"endpoint":"","bucket":"","accessKey":"","accessSecret":"","enablePathStyleAccess":false,"enablePublicAccess":true}', ''];
        yield 's3 缺 enablePublicAccess' => [20, '{"endpoint":"e","bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":false}', '是否公开访问不能为空'];
        yield 's3 七牛缺 domain' => [20, '{"endpoint":"s3.qiniucs.com","bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":false,"enablePublicAccess":true}', 'domain 不能为空'];
        yield 's3 domain 非 URL' => [20, '{"endpoint":"e","domain":"x","bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":false,"enablePublicAccess":true}', 'domain 必须是 URL 格式'];
    }

    #[DataProvider('violations')]
    public function testViolations(int $storage, string $config, string $expected): void
    {
        try {
            FileClientConfig::fromRequest($storage, JsonBody::decode('application/json', $config));
            self::assertSame('', $expected);
        } catch (ServiceException $e) {
            self::assertSame(400, $e->errorCode);
            self::assertSame('请求参数不正确:' . $expected, $e->errorMsg);
        }
    }

    public function testUnknownStorageIsSystemError(): void
    {
        $this->expectException(\RuntimeException::class);
        $this->expectExceptionMessage('未知的文件存储器 2');

        FileClientConfig::fromRequest(2, new \stdClass());
    }

    public function testJsonOrderAndEscaping(): void
    {
        $config = FileClientConfig::fromRequest(10, JsonBody::decode('application/json', '{"domain":"http://a<b>","basePath":"/t","@class":"x","extra":1}'));

        self::assertSame(
            '{"@class":"cn.iocoder.yudao.module.infra.framework.file.core.client.local.LocalFileClientConfig","basePath":"/t","domain":"http://a<b>"}',
            $config->toJson(),
        );
    }

    public function testNestedValuesKeepNumbers(): void
    {
        $config = FileClientConfig::fromMap(1, JsonBody::decode('application/json', '{"domain":{"a":[12345678901234567890,9007199254740993,"中/"],"b":null}}'));

        self::assertSame('{"a":[12345678901234567890,9007199254740993,"中/"],"b":null}', $config->string('domain'));
    }

    /**
     * @return iterable<string, array{string, string}>
     */
    public static function bigDecimals(): iterable
    {
        yield '整数' => ['100.0', '100.0'];
        yield '小数' => ['1.0E-4', '0.00010'];
        yield '科学' => ['1.0E-7', '1.0E-7'];
        yield '大数' => ['1.0E7', '1.0E+7'];
        yield '负数' => ['-1.5E7', '-1.5E+7'];
        yield '边界' => ['1.0E-6', '0.0000010'];
    }

    #[DataProvider('bigDecimals')]
    public function testBigDecimalString(string $input, string $expected): void
    {
        self::assertSame($expected, FileClientConfig::bigDecimalString($input));
    }

    /**
     * @return iterable<string, array{string, int, string}>
     */
    public static function badSaveBodies(): iterable
    {
        yield '缺 name' => ['{"storage":1,"config":{}}', 400, '请求参数不正确:配置名不能为空'];
        yield '缺 storage' => ['{"name":"n","config":{}}', 400, '请求参数不正确:存储器不能为空'];
        yield '缺 config' => ['{"name":"n","storage":1}', 400, '请求参数不正确:存储配置不能为空'];
        yield 'config 空串' => ['{"name":"n","storage":1,"config":""}', 400, '请求参数类型错误:'];
        yield 'config 控制字符与空格' => ['{"name":"n","storage":1,"config":" \t\u0001"}', 400, '请求参数类型错误:'];
        yield 'config 非空字符串' => ['{"name":"n","storage":1,"config":"x"}', 400, '请求参数类型错误:config'];
        yield 'config 全角空格' => ['{"name":"n","storage":1,"config":"　"}', 400, '请求参数类型错误:config'];
        yield 'config 数组' => ['{"name":"n","storage":1,"config":[]}', 400, '请求参数类型错误:config'];
        yield 'config 数字' => ['{"name":"n","storage":1,"config":1}', 400, '请求参数类型错误:config'];
        yield 'config 布尔' => ['{"name":"n","storage":1,"config":true}', 400, '请求参数类型错误:config'];
    }

    #[DataProvider('badSaveBodies')]
    public function testSaveReqVOBinding(string $body, int $code, string $message): void
    {
        try {
            FileConfigSaveReqVO::fromJson(JsonBody::decode('application/json', $body));
            self::fail('应当失败');
        } catch (ServiceException $e) {
            self::assertSame($code, $e->errorCode);
            self::assertSame($message, $e->errorMsg);
        }
    }

    /**
     * MyBatis-Plus AbstractJsonTypeHandler：StringUtils.isBlank（每个字符 Character.isWhitespace）时读成 null。
     */
    public function testBlankStoredConfigIsNull(): void
    {
        foreach ([null, '', ' ', "\t\n\r\x0B\x0C", "\x1C\x1F", "\u{3000}", "\u{2003}\u{2028}\u{2029}"] as $blank) {
            self::assertNull(FileConfigDO::parseConfig($blank), $blank === null ? 'null' : bin2hex($blank));
        }
        // 不换行空格不是 Character.isWhitespace：按非空白解析，失败为系统异常
        foreach (["\u{00A0}", "\u{2007}", "\u{202F}", ' x '] as $text) {
            try {
                FileConfigDO::parseConfig($text);
                self::fail('应解析失败：' . bin2hex($text));
            } catch (ServiceException) {
                self::fail('应按系统异常：' . bin2hex($text));
            } catch (\RuntimeException) {
                $this->addToAssertionCount(1);
            }
        }
        self::assertSame('d', FileConfigDO::parseConfig(" {\"@class\":\"old.DBFileClientConfig\",\"domain\":\"d\"}\n")?->string('domain'));
    }

    public function testLockedTargetsKeepOnlyLockedIdsOnce(): void
    {
        $locked = [3 => false, 5 => true, 9 => false];

        self::assertSame([5, 3], FileConfigService::lockedTargets($locked, [7, 5, 3, 5, 11, 3]));
        self::assertSame([], FileConfigService::lockedTargets($locked, [1, 2]));
        self::assertSame([], FileConfigService::lockedTargets([], [3]));
    }

    public function testSaveReqVOKeepsConfigObject(): void
    {
        $req = FileConfigSaveReqVO::fromJson(JsonBody::decode('application/json', '{"id":"7","name":"","storage":"1","config":{"domain":"http://a"},"remark":null}'));

        self::assertSame(7, $req->id);
        self::assertSame('', $req->name);
        self::assertSame(1, $req->storage);
        self::assertSame('http://a', $req->config->domain);
        self::assertNull($req->remark);
    }
}
