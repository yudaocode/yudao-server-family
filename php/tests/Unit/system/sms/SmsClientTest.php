<?php

declare(strict_types=1);

namespace tests\Unit\system\sms;

use app\framework\apilog\StringUtils;
use app\system\notify\NotifyJson;
use app\system\sms\client\ChannelException;
use app\system\sms\client\HuaweiSmsClient;
use app\system\sms\client\JavaError;
use app\system\sms\client\JavaLang;
use app\system\sms\client\SmsClient;
use app\system\sms\client\SmsClientOptions;
use app\system\sms\client\SmsClients;
use app\system\sms\client\TencentSmsClient;
use app\system\sms\SmsConstants;
use PHPUnit\Framework\TestCase;

/**
 * 五个渠道客户端，用例与 Go `go/internal/system/sms/client_test.go` 一一对应。签名向量是 Java 各客户端签名逻辑的实测输出
 * （output/probes/sms/vectors.txt，固定时间、随机数与密钥）：阿里云、华为云、七牛云的时间为 2026-12-05T04:05:06Z，
 * 腾讯云与钉钉为 2025-12-05T04:05:06Z（毫秒 1764907506000）。
 */
final class SmsClientTest extends TestCase
{
    private const array VECTORS = [
        'ALIYUN_QUERY' => 'OutId=1024&PhoneNumbers=15601691300&SignName=%E8%8A%8B%E9%81%93%E6%BA%90%E7%A0%81&TemplateCode=SMS_207945135&TemplateParam=%7B%22code%22%3A9527%2C%22name%22%3A%22%E8%8A%8B%20%E9%81%93%2A~%22%7D',
        'ALIYUN_AUTH' => 'ACS3-HMAC-SHA256 Credential=LTAIkey, SignedHeaders=host;x-acs-action;x-acs-content-sha256;x-acs-date;x-acs-signature-nonce;x-acs-version, Signature=9c2ad970ff680809f2670eac5ad4d997eb21eca66964f2ec303cb3c1aaba6251',
        'TENCENT_BODY' => '{"PhoneNumberSet":["15601691300"],"SignName":"芋道源码","SmsSdkAppId":"1400000001","TemplateId":"1234567","TemplateParamSet":["9527","芋 道"]}',
        'TENCENT_AUTH' => 'TC3-HMAC-SHA256 Credential=AKIDsecretId/2025-12-05/sms/tc3_request, SignedHeaders=content-type;host;x-tc-action, Signature=1d2d30911da5ad4013ce3d455fdd2dbfddaedbf1d56253a170157a9fa163580d',
        'TENCENT_TEMPLATE_BODY' => '{"International":0,"TemplateIdSet":[1234567]}',
        'HUAWEI_BODY' => 'from=8824000001&to=15601691300&templateId=tpl+id&templateParas=%5B%229527%22%2C%22%E8%8A%8B+%E9%81%93%22%5D&statusCallback=https%3A%2F%2Fexample.com%2Fcb%3Fa%3D1&extend=1024',
        'HUAWEI_AUTH' => 'SDK-HMAC-SHA256 Access=hwAppKey, SignedHeaders=content-type;host;x-sdk-date, Signature=0cd72680354351f6c1006cc83d5144c190bf7a89e86d69dd2aa78db6ca6ca112',
        'QINIU_BODY' => '{"template_id":"tpl-1","mobile":"15601691300","parameters":{"code":9527,"name":"芋 道"},"seq":"1024"}',
        'QINIU_AUTH' => 'Qiniu qnAccess:alYPgdF97vugJbHqxmfOKbL-xZQ',
        'QINIU_GET_AUTH' => 'Qiniu qnAccess:Gdk0qEf3sBXb-39-rEnUD_HxL-I',
        'DINGTALK_SIGN' => 'rnI53A1TVzN+hVwpm7w9KhCQ3iP0DbTrq+FOlYYDsdI=',
        'DINGTALK_CONTENT' => "【模拟短信】\n手机号：15601691300\n短信日志编号：1024\n模板参数：{code=9527, name=芋 道}",
    ];

    private const string ALIYUN_TIME = '2026-12-05T04:05:06Z';
    private const string TENCENT_TIME = '2025-12-05T04:05:06Z';
    private const string NONCE = '0f8fad5b-d9cb-469f-a165-70867728950e';
    private const string SERIAL_NO = '11111111-2222-4333-8444-555555555555';
    private const string SECRET_MARKER = 'SECRET_TOKEN_123';

    private static function options(FakeSmsHttp $http, string $now, string $uuid = self::NONCE): SmsClientOptions
    {
        $time = new \DateTimeImmutable($now);

        return new SmsClientOptions($http, new \DateTimeZone('Asia/Shanghai'), static fn(): \DateTimeImmutable => $time, static fn(): string => $uuid);
    }

    /**
     * @param array{0: string, 1: ?string, 2: ?string, 3: ?string, 4: ?string} $props 编码、签名、apiKey、apiSecret、回调地址
     */
    private static function client(FakeSmsHttp $http, string $now, array $props, string $uuid = self::NONCE): SmsClient
    {
        return SmsClients::create($props[0], $props[2], $props[3], $props[1], $props[4], self::options($http, $now, $uuid));
    }

    /** @return array{0: string, 1: ?string, 2: ?string, 3: ?string, 4: ?string} */
    private static function aliyun(): array
    {
        return [SmsConstants::CHANNEL_ALIYUN, '芋道源码', 'LTAIkey', 'aliSecret', null];
    }

    /** @return array{0: string, 1: ?string, 2: ?string, 3: ?string, 4: ?string} */
    private static function tencent(): array
    {
        return [SmsConstants::CHANNEL_TENCENT, '芋道源码', 'AKIDsecretId 1400000001', 'tcSecret', null];
    }

    /** @return array{0: string, 1: ?string, 2: ?string, 3: ?string, 4: ?string} */
    private static function huawei(): array
    {
        return [SmsConstants::CHANNEL_HUAWEI, 'sign', 'hwAppKey 8824000001', 'hwSecret', 'https://example.com/cb?a=1'];
    }

    /** @return array{0: string, 1: ?string, 2: ?string, 3: ?string, 4: ?string} */
    private static function qiniu(): array
    {
        return [SmsConstants::CHANNEL_QINIU, null, 'qnAccess', 'qnSecret', null];
    }

    /** @return array{0: string, 1: ?string, 2: ?string, 3: ?string, 4: ?string} */
    private static function dingTalk(): array
    {
        return [SmsConstants::CHANNEL_DEBUG_DING_TALK, null, self::SECRET_MARKER, 'SECdingSecret', null];
    }

    /**
     * 模板参数：键与 JSON 文本交替，值按 Jackson 读取。
     *
     * @return list<array{0: string, 1: mixed}>
     */
    private static function params(string ...$pairs): array
    {
        $result = [];
        for ($i = 0; $i + 1 < count($pairs); $i += 2) {
            $object = NotifyJson::decodeTemplateParams('{"v":' . $pairs[$i + 1] . '}');
            self::assertNotNull($object);
            $result[] = [$pairs[$i], $object->v];
        }

        return $result;
    }

    private static function describeString(?string $value): string
    {
        return $value === null ? 'nil' : StringUtils::quote($value);
    }

    /**
     * @param array{success: bool, apiCode: ?string, apiMsg: ?string, apiRequestId: ?string, serialNo: ?string} $r
     */
    private static function describeSend(array $r): string
    {
        return implode(' ', [$r['success'] ? 'true' : 'false', self::describeString($r['apiCode']), self::describeString($r['apiMsg']),
            self::describeString($r['apiRequestId']), self::describeString($r['serialNo'])]);
    }

    /**
     * @param array{id: ?string, content: ?string, auditStatus: ?int, auditReason: ?string}|null $r
     */
    private static function describeTemplate(?array $r): string
    {
        if ($r === null) {
            return '<nil>';
        }

        return implode(' ', [self::describeString($r['id']), self::describeString($r['content']),
            $r['auditStatus'] === null ? 'nil' : (string) $r['auditStatus'], self::describeString($r['auditReason'])]);
    }

    /**
     * @param array{success: ?bool, errorCode: ?string, errorMsg: ?string, mobile: ?string, receiveTime: ?\DateTimeImmutable, serialNo: ?string, logId: ?int} $r
     */
    private static function describeReceive(array $r): string
    {
        return implode(' ', [
            $r['success'] === null ? 'nil' : ($r['success'] ? 'true' : 'false'),
            self::describeString($r['errorCode']), self::describeString($r['errorMsg']), self::describeString($r['mobile']),
            $r['receiveTime'] === null ? 'nil' : HutoolProbeTest::localDateTimeString($r['receiveTime']) . '@' . $r['receiveTime']->getTimezone()->getName(),
            self::describeString($r['serialNo']), $r['logId'] === null ? 'nil' : (string) $r['logId'],
        ]);
    }

    /**
     * @return list<string>
     */
    private static function parseReceive(SmsClient $client, string $text): array
    {
        return array_map(self::describeReceive(...), $client->parseReceiveStatus($text));
    }

    private static function errorOf(\Closure $call): string
    {
        try {
            $call();
        } catch (JavaError $e) {
            return $e->javaClass . ': ' . $e->javaMessage;
        } catch (ChannelException $e) {
            return '<' . $e->getMessage() . '>';
        }

        return '<无异常>';
    }

    /**
     * @param non-empty-string $want
     */
    private static function assertError(string $want, \Closure $call, string $message = ''): void
    {
        $got = self::errorOf($call);
        self::assertStringStartsWith($want, $got, $message);
    }

    private static function query(string $url): string
    {
        return (string) parse_url($url, PHP_URL_QUERY);
    }


    // ========== 与 Java 签名向量逐字节比对 ==========

    public function testAliyunSendMatchesJavaVector(): void
    {
        $http = new FakeSmsHttp('{"Code":"OK","Message":"OK","BizId":"b1","RequestId":"r1"}');
        $result = self::client($http, self::ALIYUN_TIME, self::aliyun())->sendSms(1024, '15601691300', 'SMS_207945135', self::params('code', '9527', 'name', '"芋 道*~"'));
        $got = $http->last();
        self::assertSame(self::VECTORS['ALIYUN_QUERY'], self::query($got['url']));
        self::assertSame(self::VECTORS['ALIYUN_AUTH'], $got['headers']['Authorization']);
        self::assertSame(['POST', 'dysmsapi.aliyuncs.com', 'https://dysmsapi.aliyuncs.com?', ''], [$got['method'], $got['host'], explode('?', $got['url'])[0] . '?', $got['body']]);
        self::assertSame('SendSms', $got['headers']['x-acs-action']);
        self::assertSame('2017-05-25', $got['headers']['x-acs-version']);
        self::assertSame('2026-12-05T04:05:06Z', $got['headers']['x-acs-date']);
        self::assertSame(self::NONCE, $got['headers']['x-acs-signature-nonce']);
        self::assertSame('e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855', $got['headers']['x-acs-content-sha256']);
        self::assertSame('application/x-www-form-urlencoded;charset=UTF-8', $got['headers']['Content-Type']);
        self::assertSame('true "OK" "OK" "r1" "b1"', self::describeSend($result));
    }

    public function testTencentSendMatchesJavaVector(): void
    {
        $http = new FakeSmsHttp('{"Response":{"SendStatusSet":[{"SerialNo":"s1","PhoneNumber":"+8615601691300","Fee":1,"Code":"Ok","Message":"send success"}],"RequestId":"r1"}}');
        $result = self::client($http, self::TENCENT_TIME, self::tencent())->sendSms(1024, '15601691300', '1234567', self::params('code', '9527', 'name', '"芋 道"'));
        $got = $http->last();
        self::assertSame(self::VECTORS['TENCENT_BODY'], $got['body']);
        self::assertSame(self::VECTORS['TENCENT_AUTH'], $got['headers']['Authorization']);
        self::assertSame(['POST', 'sms.tencentcloudapi.com', 'https://sms.tencentcloudapi.com'], [$got['method'], $got['host'], $got['url']]);
        self::assertSame('application/json; charset=utf-8', $got['headers']['Content-Type']);
        self::assertSame('SendSms', $got['headers']['X-TC-Action']);
        self::assertSame('1764907506', $got['headers']['X-TC-Timestamp']);
        self::assertSame('2021-01-11', $got['headers']['X-TC-Version']);
        self::assertSame('ap-guangzhou', $got['headers']['X-TC-Region']);
        self::assertSame('true nil "send success" "r1" "s1"', self::describeSend($result));
    }

    public function testTencentTemplateBodyMatchesJavaVector(): void
    {
        $http = new FakeSmsHttp('{"Response":{"DescribeTemplateStatusSet":[{"TemplateId":1234567,"TemplateContent":"验证码{1}","StatusCode":0,"ReviewReply":""}],"RequestId":"r"}}');
        $result = self::client($http, self::TENCENT_TIME, self::tencent())->getSmsTemplate('1234567');
        self::assertSame(self::VECTORS['TENCENT_TEMPLATE_BODY'], $http->last()['body']);
        self::assertSame('DescribeSmsTemplateList', $http->last()['headers']['X-TC-Action']);
        self::assertSame('"1234567" "验证码{1}" 2 ""', self::describeTemplate($result));
    }

    public function testHuaweiSendMatchesJavaVector(): void
    {
        $http = new FakeSmsHttp('{"code":"000000","description":"Success","result":[{"total":1,"originTo":"+8615601691300","createTime":"2026-12-05T04:05:06Z","from":"8824000001","smsMsgId":"m1","countryId":"CN","status":"000000"}]}');
        $result = self::client($http, self::ALIYUN_TIME, self::huawei())->sendSms(1024, '15601691300', 'tpl id', self::params('code', '9527', 'name', '"芋 道"'));
        $got = $http->last();
        self::assertSame(self::VECTORS['HUAWEI_BODY'], $got['body']);
        self::assertSame(self::VECTORS['HUAWEI_AUTH'], $got['headers']['Authorization']);
        self::assertSame(['POST', 'smsapi.cn-north-4.myhuaweicloud.com:443', 'https://smsapi.cn-north-4.myhuaweicloud.com:443/sms/batchSendSms/v1'], [$got['method'], $got['host'], $got['url']]);
        self::assertSame('20261205T040506Z', $got['headers']['X-Sdk-Date']);
        self::assertSame('application/x-www-form-urlencoded', $got['headers']['Content-Type']);
        self::assertSame('true "000000" nil nil "m1"', self::describeSend($result));
    }

    public function testQiniuMatchesJavaVector(): void
    {
        $http = new FakeSmsHttp('{"message_id":"m1"}');
        $client = self::client($http, self::ALIYUN_TIME, self::qiniu());
        $result = $client->sendSms(1024, '15601691300', 'tpl-1', self::params('code', '9527', 'name', '"芋 道"'));
        $got = $http->last();
        self::assertSame(self::VECTORS['QINIU_BODY'], $got['body']);
        self::assertSame(self::VECTORS['QINIU_AUTH'], $got['headers']['Authorization']);
        self::assertSame(
            ['POST', 'sms.qiniuapi.com', 'https://sms.qiniuapi.com/v1/message/single', '20261205T040506Z', 'application/json'],
            [$got['method'], $got['host'], $got['url'], $got['headers']['X-Qiniu-Date'], $got['headers']['Content-Type']],
        );
        self::assertSame('true nil nil nil "m1"', self::describeSend($result));

        // 模板查询：GET，签名里没有请求体
        $http->reply('{"id":"tpl-1","template":"验证码${code}","audit_status":"passed","reject_reason":""}');
        $template = $client->getSmsTemplate('tpl-1');
        $got = $http->last();
        self::assertSame(self::VECTORS['QINIU_GET_AUTH'], $got['headers']['Authorization']);
        self::assertSame(['GET', 'https://sms.qiniuapi.com/v1/template/tpl-1', null], [$got['method'], $got['url'], $got['body']]);
        self::assertSame('"tpl-1" "验证码${code}" 2 ""', self::describeTemplate($template));
    }

    public function testDingTalkMatchesJavaVector(): void
    {
        $http = new FakeSmsHttp('{"errcode":0,"errmsg":"ok"}');
        $result = self::client($http, self::TENCENT_TIME, self::dingTalk(), self::SERIAL_NO)->sendSms(1024, '15601691300', 'ignored', self::params('code', '9527', 'name', '"芋 道"'));
        $got = $http->last();
        // sign 不做 URL 编码，同 Java
        self::assertSame('https://oapi.dingtalk.com/robot/send?access_token=' . self::SECRET_MARKER . '&timestamp=1764907506000&sign=' . self::VECTORS['DINGTALK_SIGN'], $got['url']);
        self::assertSame(['POST', 'oapi.dingtalk.com'], [$got['method'], $got['host']]);
        // Java 的请求体是 HashMap，遍历顺序为 text 在前、msgtype 在后
        self::assertSame('{"text":{"content":' . StringUtils::quote(self::VECTORS['DINGTALK_CONTENT']) . '},"msgtype":"text"}', $got['body']);
        self::assertSame('application/json;charset=UTF-8', $got['headers']['Content-Type']);
        self::assertSame('true "0" nil nil "' . self::SERIAL_NO . '"', self::describeSend($result));
    }

    // ========== 各渠道的响应与异常 ==========

    public function testAliyunSendAndTemplateBranches(): void
    {
        $http = new FakeSmsHttp();
        $client = self::client($http, self::ALIYUN_TIME, self::aliyun());
        $http->reply('{"Code":"isv.BUSINESS_LIMIT_CONTROL","Message":"触发限流","RequestId":"r2"}');
        self::assertSame('false "isv.BUSINESS_LIMIT_CONTROL" "触发限流" "r2" nil', self::describeSend($client->sendSms(1, '1', 'T', [])));
        self::assertStringContainsString('TemplateParam=%7B%7D', self::query($http->last()['url']));

        // 重复的参数名：位置取第一次、值取最后一次
        $http->reply('{"Code":"OK"}');
        $client->sendSms(1, '1', 'T', self::params('a', '1', 'b', '2', 'a', '3'));
        self::assertStringContainsString('TemplateParam=' . JavaLang::percentCode('{"a":3,"b":2}'), self::query($http->last()['url']));

        $status = static function (string $response) use ($http, $client): ?array {
            $http->reply($response);

            return $client->getSmsTemplate('SMS_1');
        };
        foreach (['0' => '1', '1' => '2', '2' => '3', '"1"' => '2'] as $code => $want) {
            self::assertSame('"SMS_1" "内容" ' . $want . ' "原因"', self::describeTemplate($status('{"Code":"OK","TemplateCode":"SMS_1","TemplateContent":"内容","TemplateStatus":' . $code . ',"Reason":"原因"}')), (string) $code);
        }
        self::assertSame('TemplateCode=SMS_1', self::query($http->last()['url']));
        self::assertSame('GetSmsTemplate', $http->last()['headers']['x-acs-action']);
        self::assertNull($status('{"Code":"isv.TEMPLATE_MISSING","Message":"x"}'));
        self::assertError('IllegalArgumentException: 未知审核状态(3)', static fn() => $status('{"Code":"OK","TemplateStatus":3}'));
        self::assertError('NullPointerException', static fn() => $status('{"Code":"OK"}'));
        self::assertError('NullPointerException', static fn() => $status('{"Code":"OK","TemplateStatus":null}'));
        self::assertSame('nil nil 2 nil', self::describeTemplate($status('{"Code":"OK","TemplateStatus":1,"Reason":null}')));
    }

    public function testAliyunRequiresSignature(): void
    {
        $http = new FakeSmsHttp();
        foreach ([null, '', "  \t"] as $signature) {
            $props = self::aliyun();
            $props[1] = $signature;
            $client = self::client($http, self::ALIYUN_TIME, $props);
            self::assertError('IllegalArgumentException: 短信签名不能为空', static fn() => $client->sendSms(1, '1', 'T', []));
        }
        self::assertCount(0, $http->requests);
    }

    public function testTencentBranches(): void
    {
        $http = new FakeSmsHttp();
        $client = self::client($http, self::TENCENT_TIME, self::tencent());
        $send = static function (string $response) use ($http, $client): array {
            $http->reply($response);

            return $client->sendSms(1, '13800000000', '100', self::params('k', '1.0'));
        };
        self::assertSame('false "AuthFailure.SignatureFailure" "签名失败" "r1" nil', self::describeSend($send('{"Response":{"Error":{"Code":"AuthFailure.SignatureFailure","Message":"签名失败"},"RequestId":"r1"}}')));
        self::assertStringContainsString('"TemplateParamSet":["1.0"]', (string) $http->last()['body']);
        self::assertSame('false nil "超限" "r1" ""', self::describeSend($send('{"Response":{"SendStatusSet":[{"Code":"LimitExceeded.PhoneNumberDailyLimit","Message":"超限","SerialNo":""}],"RequestId":"r1"}}')));
        foreach ([
            '{}' => 'NullPointerException',
            '{"Response":null}' => 'NullPointerException',
            '{"Response":{"RequestId":"r"}}' => 'NullPointerException',
            '{"Response":{"SendStatusSet":[]}}' => 'NullPointerException',
            '{"Response":{"SendStatusSet":"abc"}}' => 'JSONException',
            '{"Response":[1]}' => 'ClassCastException',
        ] as $body => $class) {
            self::assertError($class, static fn() => $send($body), $body);
        }
        // SendStatusSet 里是数字：Hutool 当成空对象，各字段都是 null
        self::assertSame('false nil nil nil nil', self::describeSend($send('{"Response":{"SendStatusSet":[1]}}')));

        // 没有 SignName 时 Hutool 不写该键
        $props = self::tencent();
        $props[1] = null;
        $http->reply('{"Response":{"SendStatusSet":[{"Code":"Ok"}]}}');
        self::client($http, self::TENCENT_TIME, $props)->sendSms(1, '1', '2', []);
        self::assertSame('{"PhoneNumberSet":["1"],"SmsSdkAppId":"1400000001","TemplateId":"2","TemplateParamSet":[]}', $http->last()['body']);
    }

    public function testTencentTemplateBranches(): void
    {
        $http = new FakeSmsHttp();
        $client = self::client($http, self::TENCENT_TIME, self::tencent());
        $get = static function (string $templateId, string $response) use ($http, $client): ?array {
            $http->reply($response);

            return $client->getSmsTemplate($templateId);
        };
        $set = static fn(string $item): string => '{"Response":{"DescribeTemplateStatusSet":[' . $item . '],"RequestId":"r"}}';
        foreach (['1' => '1', '0' => '2', '-1' => '3'] as $code => $want) {
            self::assertSame('"007" "内容" ' . $want . ' "回复"', self::describeTemplate($get('007', $set('{"TemplateContent":"内容","StatusCode":' . $code . ',"ReviewReply":"回复"}'))));
        }
        self::assertSame('{"International":0,"TemplateIdSet":[7]}', $http->last()['body']);
        self::assertError('IllegalArgumentException: 未知审核状态(2)', static fn() => $get('1', $set('{"TemplateContent":"c","StatusCode":2,"ReviewReply":"r"}')));
        self::assertError('NullPointerException', static fn() => $get('1', $set('{"StatusCode":0,"ReviewReply":"r"}')));
        self::assertError('NullPointerException', static fn() => $get('1', $set('{"TemplateContent":"c","ReviewReply":"r"}')));
        self::assertError('NullPointerException', static fn() => $get('1', $set('{"TemplateContent":"c","StatusCode":0}')));
        self::assertError('NullPointerException', static fn() => $get('1', $set('')));
        self::assertError('NullPointerException', static fn() => $get('1', '{"Response":{"Error":{"Code":"X","Message":"m"},"RequestId":"r"}}'));
        // ReviewReply 为 JSON null 时 toString 是 "null"
        self::assertSame('"1" "c" 2 "null"', self::describeTemplate($get('1', $set('{"TemplateContent":"c","StatusCode":0,"ReviewReply":null}'))));

        $before = count($http->requests);
        foreach (['abc' => 'For input string: "abc"', '' => 'For input string: ""', ' 1' => 'For input string: " 1"',
            '2147483648' => 'For input string: "2147483648"', '1.5' => 'For input string: "1.5"'] as $input => $message) {
            self::assertError('NumberFormatException: ' . $message, static fn() => $client->getSmsTemplate((string) $input));
        }
        self::assertCount($before, $http->requests, '模板编号不是整数时不应发请求');
    }

    public function testHuaweiBranches(): void
    {
        $http = new FakeSmsHttp();
        $client = self::client($http, self::ALIYUN_TIME, self::huawei());
        $send = static function (string $response) use ($http, $client): array {
            $http->reply($response);

            return $client->sendSms(9, '13800000000', 'tpl', []);
        };
        self::assertSame('false "E000510" "Unauthorized" nil nil', self::describeSend($send('{"code":"E000510","description":"Unauthorized"}')));
        self::assertSame('from=8824000001&to=13800000000&templateId=tpl&templateParas=%5B%5D&statusCallback=https%3A%2F%2Fexample.com%2Fcb%3Fa%3D1&extend=9', $http->last()['body']);
        self::assertSame('false "E200015" nil nil "m2"', self::describeSend($send('{"code":"E200015","description":"x","result":[{"smsMsgId":"m2","status":"E200015"}]}')));
        foreach ([
            '{"code":"000000","result":[]}' => 'NullPointerException',
            '{"code":"000000","result":null}' => 'NullPointerException',
            '{"code":"000000","result":"abc"}' => 'JSONException',
            '{"code":"000000","result":{"a":1}}' => 'ClassCastException',
            '{"code":"000000","result":[[1]]}' => 'ClassCastException',
            '{"code":"000000","result":["{"]}' => 'JSONException',
            '{"code":"000000","result":[null,1]}' => 'NullPointerException',
        ] as $body => $class) {
            self::assertError($class, static fn() => $send($body), $body);
        }

        // 回调地址与手机号为空时整段不写（含前面的 &）
        $props = self::huawei();
        $props[4] = null;
        $http->reply('{"code":"000000","result":[{"smsMsgId":"m"}]}');
        self::client($http, self::ALIYUN_TIME, $props)->sendSms(9, '', 'tpl', []);
        self::assertSame('from=8824000001&templateId=tpl&templateParas=%5B%5D&extend=9', $http->last()['body']);

        // 模板查询不联网：只校验「编号 sender」
        $before = count($http->requests);
        self::assertSame('"tpl8823 sender" nil 2 nil', self::describeTemplate($client->getSmsTemplate('tpl8823 sender')));
        foreach (['tpl', 'a b c', 'a  b', '', ' '] as $id) {
            self::assertError('IllegalArgumentException: 格式不正确，需要满足：apiTemplateId sender', static fn() => $client->getSmsTemplate($id), $id);
        }
        self::assertNotNull($client->getSmsTemplate('a b '));
        self::assertCount($before, $http->requests);
    }

    public function testQiniuBranches(): void
    {
        $http = new FakeSmsHttp();
        $client = self::client($http, self::ALIYUN_TIME, self::qiniu());
        $send = static function (string $response) use ($http, $client): array {
            $http->reply($response);

            return $client->sendSms(9, '13800000000', 'tpl', self::params('k', '"v"'));
        };
        self::assertSame('false "BadToken" "bad token" "rid" nil', self::describeSend($send('{"error":"BadToken","message":"bad token","request_id":"rid"}')));
        self::assertSame('true nil nil nil "m"', self::describeSend($send('{"error":"","message_id":"m"}')));
        self::assertSame('false nil nil nil nil', self::describeSend($send('{}')));
        self::assertSame('true nil nil nil nil', self::describeSend($send('{"message_id":null}')));

        $get = static function (string $response) use ($http, $client): ?array {
            $http->reply($response);

            return $client->getSmsTemplate('tpl-1');
        };
        foreach (['passed' => '2', 'reviewing' => '1', 'rejected' => '3'] as $status => $want) {
            self::assertSame('"tpl-1" "t" ' . $want . ' "r"', self::describeTemplate($get('{"id":"tpl-1","template":"t","audit_status":"' . $status . '","reject_reason":"r"}')));
        }
        // Java 的 String.format("未知审核状态(%str)", status) 在状态后多出字面量 "tr"
        self::assertError('IllegalArgumentException: 未知审核状态(weirdtr)', static fn() => $get('{"audit_status":"weird"}'));
        self::assertError('NullPointerException', static fn() => $get('{"error":"NotFound","message":"x"}'));
    }

    public function testDingTalkBranches(): void
    {
        $http = new FakeSmsHttp();
        $client = self::client($http, self::TENCENT_TIME, self::dingTalk(), self::SERIAL_NO);
        $send = static function (string $response) use ($http, $client): array {
            $http->reply($response);

            return $client->sendSms(1, '13800000000', 'x', []);
        };
        $serial = '"' . self::SERIAL_NO . '"';
        foreach ([
            '{"errcode":310000,"errmsg":"sign not match"}' => 'false "310000" nil nil ' . $serial,
            '{"errcode":"0","errorMsg":"ok"}' => 'true "0" "ok" nil ' . $serial,
            '{"errcode":0.0}' => 'false "0.0" nil nil ' . $serial,
            '{}' => 'false nil nil nil ' . $serial,
            '' => 'false nil nil nil ' . $serial,
            'null' => 'false nil nil nil ' . $serial,
            '{"errcode":null}' => 'false nil nil nil ' . $serial,
        ] as $response => $want) {
            self::assertSame($want, self::describeSend($send((string) $response)), (string) $response);
        }
        foreach (['[1]', 'not json', '"x"', ' ', '<html>' . self::SECRET_MARKER . '</html>'] as $response) {
            self::assertSame('<' . ChannelException::NOT_JSON . '>', self::errorOf(static fn() => $send($response)), $response);
        }
        // 内容里的模板参数：重复键只出现一次，值是 Java toString
        $http->reply('{"errcode":0}');
        $client->sendSms(7, 'm', 'x', self::params('a', '1', 'b', '{"x":[1,null,"s"]}', 'a', '2.50', 'c', 'null'));
        self::assertSame('{"text":{"content":"【模拟短信】\n手机号：m\n短信日志编号：7\n模板参数：{a=2.5, b={x=[1, null, s]}, c=null}"},"msgtype":"text"}', $http->last()['body']);

        self::assertSame('"tpl" "" 2 ""', self::describeTemplate($client->getSmsTemplate('tpl')));
        self::assertError('UnsupportedOperationException: 模拟短信客户端，暂时无需解析回调', static fn() => $client->parseReceiveStatus('[]'));
    }

    public function testNonJsonResponses(): void
    {
        $http = new FakeSmsHttp();
        foreach (['阿里云' => self::aliyun(), '腾讯云' => self::tencent(), '华为云' => self::huawei(), '七牛云' => self::qiniu(), '钉钉' => self::dingTalk()] as $name => $props) {
            $client = self::client($http, self::TENCENT_TIME, $props);
            // 网关错误页回显请求参数：不能出现在错误里
            $http->reply('<html>Bad Gateway ' . self::SECRET_MARKER . '</html>');
            self::assertSame('<' . ChannelException::NOT_JSON . '>', self::errorOf(static fn() => $client->sendSms(1, '13800000000', 'tpl', [])), $name);
            if ($props[0] !== SmsConstants::CHANNEL_DEBUG_DING_TALK) {
                $http->reply('');
                self::assertSame('<' . ChannelException::NOT_JSON . '>', self::errorOf(static fn() => $client->sendSms(1, '13800000000', 'tpl', [])), $name . ' 空响应体');
            }
        }
    }

    // ========== 创建客户端 ==========

    public function testCreateAssertions(): void
    {
        $options = SmsClientOptions::defaults(new \DateTimeZone('Asia/Shanghai'));
        $cases = [
            ['OTHER', 'k', 's', 'IllegalArgumentException: 渠道类型(null) 为空'],
            ['', 'k', 's', 'IllegalArgumentException: 渠道类型(null) 为空'],
            ['aliyun', 'k', 's', 'IllegalArgumentException: 渠道类型(null) 为空'],
            [SmsConstants::CHANNEL_ALIYUN, null, 's', 'IllegalArgumentException: apiKey 不能为空'],
            [SmsConstants::CHANNEL_ALIYUN, '', 's', 'IllegalArgumentException: apiKey 不能为空'],
            [SmsConstants::CHANNEL_ALIYUN, 'k', null, 'IllegalArgumentException: apiSecret 不能为空'],
            [SmsConstants::CHANNEL_ALIYUN, null, null, 'IllegalArgumentException: apiKey 不能为空'],
            [SmsConstants::CHANNEL_QINIU, 'k', '', 'IllegalArgumentException: apiSecret 不能为空'],
            [SmsConstants::CHANNEL_DEBUG_DING_TALK, null, 's', 'IllegalArgumentException: apiKey 不能为空'],
            [SmsConstants::CHANNEL_TENCENT, null, null, 'IllegalArgumentException: apiSecret 不能为空'],
            [SmsConstants::CHANNEL_TENCENT, null, 's', 'IllegalArgumentException: apiKey 不能为空'],
            [SmsConstants::CHANNEL_TENCENT, 'id', 's', 'IllegalArgumentException: 腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]'],
            [SmsConstants::CHANNEL_TENCENT, 'a b c', 's', 'IllegalArgumentException: 腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]'],
            [SmsConstants::CHANNEL_TENCENT, 'a  b', 's', 'IllegalArgumentException: 腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]'],
            [SmsConstants::CHANNEL_HUAWEI, null, 's', 'IllegalArgumentException: apiKey 不能为空'],
            [SmsConstants::CHANNEL_HUAWEI, 'a b', null, 'IllegalArgumentException: apiSecret 不能为空'],
            [SmsConstants::CHANNEL_HUAWEI, 'ak', 's', 'IllegalArgumentException: 华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]'],
            [SmsConstants::CHANNEL_HUAWEI, 'a b c', 's', 'IllegalArgumentException: 华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]'],
        ];
        foreach ($cases as [$code, $key, $secret, $want]) {
            self::assertSame($want, self::errorOf(static fn() => SmsClients::create($code, $key, $secret, null, null, $options)), $code . ' ' . $key . ' ' . $secret);
        }
        foreach ([SmsConstants::CHANNEL_ALIYUN, SmsConstants::CHANNEL_QINIU, SmsConstants::CHANNEL_DEBUG_DING_TALK] as $code) {
            self::assertInstanceOf(SmsClient::class, SmsClients::create($code, 'k', 's', null, null, $options));
        }
    }

    public function testCombinedKeySplitsOnLastSpaceOfRawValue(): void
    {
        $options = SmsClientOptions::defaults(new \DateTimeZone('Asia/Shanghai'));
        foreach ([['id app', 'id', 'app'], [' id app', ' id', 'app'], ['id app ', 'id app', '']] as [$key, $first, $second]) {
            $tencent = SmsClients::create(SmsConstants::CHANNEL_TENCENT, $key, 's', null, null, $options);
            self::assertInstanceOf(TencentSmsClient::class, $tencent);
            self::assertSame([$first, $second], [$tencent->secretId, $tencent->sdkAppId], $key);
            $huawei = SmsClients::create(SmsConstants::CHANNEL_HUAWEI, $key, 's', null, null, $options);
            self::assertInstanceOf(HuaweiSmsClient::class, $huawei);
            self::assertSame([$first, $second], [$huawei->accessKey, $huawei->sender], $key);
        }
    }

    public function testRandomUuid(): void
    {
        $first = SmsClientOptions::randomUuid();
        $second = SmsClientOptions::randomUuid();
        self::assertNotSame($first, $second);
        self::assertMatchesRegularExpression('/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/', $first);
    }

    // ========== 回调 ==========

    public function testAliyunReceiveStatus(): void
    {
        $client = self::client(new FakeSmsHttp(), self::ALIYUN_TIME, self::aliyun());
        $got = self::parseReceive($client, '[{"send_time":"2026-12-05 04:05:06","report_time":"2026-12-05 04:05:08","success":true,"err_msg":"用户接收成功","err_code":"DELIVERED","phone_number":"15601691300","sms_size":"1","biz_id":"b1","out_id":"1024"},'
            . '{"report_time":"2026-12-05T04:05:09","success":"false","err_code":"MOBILE_NOT_ON_SERVICE","phone_number":"2","biz_id":"b2","out_id":9007199254740993},'
            . '{"report_time":"bad","success":"yes","out_id":"x"},{"success":null,"out_id":null},{}, null]');
        self::assertSame([
            'true "DELIVERED" "用户接收成功" "15601691300" 2026-12-05T04:05:08@Asia/Shanghai "b1" 1024',
            'false "MOBILE_NOT_ON_SERVICE" nil "2" 2026-12-05T04:05:09@Asia/Shanghai "b2" 9007199254740993',
            'true nil nil nil nil nil nil',
            'nil nil nil nil nil nil nil',
            'nil nil nil nil nil nil nil',
        ], $got);
        self::assertSame([], self::parseReceive($client, '[]'));
        foreach (['' => 'JSONException', '{}' => 'JSONException', 'abc' => 'JSONException', '[' => 'JSONException', 'null' => 'JSONException',
            '[1]' => 'ClassCastException', '["x"]' => 'ClassCastException', '[[]]' => 'ClassCastException'] as $text => $class) {
            self::assertError($class, static fn() => $client->parseReceiveStatus((string) $text), (string) $text);
        }
    }

    public function testTencentReceiveStatus(): void
    {
        $client = self::client(new FakeSmsHttp(), self::TENCENT_TIME, self::tencent());
        $got = self::parseReceive($client, '[{"user_receive_time":"2026-12-05 04:05:08","nationcode":"86","mobile":"15601691300","report_status":"SUCCESS","errmsg":"DELIVRD","description":"用户短信送达成功","sid":"s1"},'
            . '{"user_receive_time":"2026-12-05 04:05:09","mobile":"2","report_status":"FAIL","errmsg":"MK:0001","description":"失败","sid":"s2"},{}]');
        self::assertSame([
            'true "DELIVRD" "用户短信送达成功" "15601691300" 2026-12-05T04:05:08@Asia/Shanghai "s1" nil',
            'false "MK:0001" "失败" "2" 2026-12-05T04:05:09@Asia/Shanghai "s2" nil',
            'false nil nil nil nil nil nil',
        ], $got);
        foreach (['', '{"a":1}', 'not json', '[1]'] as $text) {
            self::assertNotSame('<无异常>', self::errorOf(static fn() => $client->parseReceiveStatus($text)), $text);
        }
    }

    public function testHuaweiReceiveStatus(): void
    {
        $client = self::client(new FakeSmsHttp(), self::ALIYUN_TIME, self::huawei());
        self::assertSame(
            ['true "DELIVRD" "ok" "+8615601691300" 2026-12-05T04:05:06@Asia/Shanghai "m1" 1024'],
            self::parseReceive($client, 'status=DELIVRD&statusDesc=ok&to=%2B8615601691300&smsMsgId=m1&updateTime=2026-12-05T04%3A05%3A06Z&extend=1024'),
        );
        // 带偏移的时间换成 UTC 墙上时间；状态不是 DELIVRD 时 success 为 false（不是 null）
        self::assertSame(
            ['false "UNDELIV" nil nil 2026-12-05T04:05:06@Asia/Shanghai nil -5'],
            self::parseReceive($client, 'status=UNDELIV&updateTime=2026-12-05T12%3A05%3A06%2B08%3A00&extend=-5'),
        );
        foreach ([
            'status=DELIVRD&extend=1' => 'NullPointerException: text',
            'status=DELIVRD&updateTime=2026-12-05T04%3A05%3A06Z' => 'NumberFormatException: Cannot parse null string',
            'updateTime=2026-12-05T04%3A05%3A06Z&extend=abc' => 'NumberFormatException: For input string: "abc"',
            'updateTime=2026-12-05T04%3A05%3A06Z&extend=9223372036854775808' => 'NumberFormatException: For input string: "9223372036854775808"',
            'updateTime=2026-12-05+04%3A05%3A06Z&extend=1' => 'DateTimeParseException',
            'updateTime=2026-12-05T04%3A05%3A06&extend=1' => 'DateTimeParseException',
            'updateTime=&extend=1' => 'DateTimeParseException',
            '' => 'NullPointerException: text',
            'updateTime=2026-12-05T04:05:06Z&updateTime=bad&extend=1' => 'DateTimeParseException',
            'updateTime=2026-12-05T04:05:06Z&extend=1&extend=2x' => 'NumberFormatException',
            'https://example.com/cb' => 'NullPointerException: text',
        ] as $text => $want) {
            self::assertError($want, static fn() => $client->parseReceiveStatus((string) $text), (string) $text);
        }
        // 最后一个同名参数生效
        self::assertSame(
            ['false nil nil nil 2026-12-05T04:05:06@Asia/Shanghai nil 2'],
            self::parseReceive($client, 'updateTime=bad&updateTime=2026-12-05T04:05:06Z&extend=1&extend=2'),
        );
    }

    public function testQiniuReceiveStatus(): void
    {
        $client = self::client(new FakeSmsHttp(), self::ALIYUN_TIME, self::qiniu());
        self::assertSame([
            'true nil "DELIVRD" "15601691300" 2025-12-05T12:05:08@Asia/Shanghai "m1" 1024',
            'false nil "REJECTD" "2" 2025-12-05T12:05:09@Asia/Shanghai "m2" 7',
        ], self::parseReceive($client, '{"items":[{"status":"DELIVRD","mobile":"15601691300","delivrd_at":1764907508,"message_id":"m1","seq":"1024","extra":1},'
            . '{"status":"REJECTD","mobile":"2","delivrd_at":"1764907509","message_id":"m2","seq":7}]}'));
        foreach (['{}', '{"items":null}', '{"items":[]}'] as $text) {
            self::assertSame([], self::parseReceive($client, $text), $text);
        }
        foreach ([
            '' => 'JSONException', '[]' => 'JSONException', 'abc' => 'JSONException',
            '{"items":5}' => 'JSONException', '{"items":{"a":1}}' => 'ClassCastException', '{"items":"abc"}' => 'JSONException',
            '{"items":[1]}' => 'ClassCastException',
            '{"items":[null]}' => 'ClassCastException',
            '{"items":[{"status":"DELIVRD"}]}' => 'NullPointerException',
            '{"items":[{"delivrd_at":"x"}]}' => 'NullPointerException',
            '{"items":[{"delivrd_at":9e18}]}' => 'DateTimeException',
        ] as $text => $class) {
            self::assertError($class, static fn() => $client->parseReceiveStatus((string) $text), (string) $text);
        }
        // 1e30：Java 的 long 拆箱结果不确定，只要求不崩溃（同 Go 不断言）
        self::errorOf(static fn() => $client->parseReceiveStatus('{"items":[{"delivrd_at":1e30}]}'));
        // items 是 JSON 数组文本时按数组解析（Hutool getJSONArray 的行为）
        self::assertCount(1, self::parseReceive($client, '{"items":"[{\"status\":\"DELIVRD\",\"delivrd_at\":1764907508}]"}'));
    }
}
