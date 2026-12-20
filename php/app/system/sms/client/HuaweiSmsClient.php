<?php

declare(strict_types=1);

namespace app\system\sms\client;

use app\framework\apilog\StringUtils;
use app\system\enums\SmsTemplateAuditStatus;
use app\system\notify\NotifyJson;

/**
 * 华为云短信（Java HuaweiSmsClient，SDK-HMAC-SHA256）。apiKey 为「accessKeyId sender」。签名用的 uri 末尾带 `/`，实际请求
 * 的地址不带（Java 现状）。
 */
final class HuaweiSmsClient extends AbstractSmsClient
{
    private const string URL = 'https://smsapi.cn-north-4.myhuaweicloud.com:443/sms/batchSendSms/v1';
    private const string HOST = 'smsapi.cn-north-4.myhuaweicloud.com:443';
    private const string SIGNED_HEADERS = 'content-type;host;x-sdk-date';

    public readonly string $accessKey;
    public readonly string $sender;

    public function __construct(string $apiKey, string $apiSecret, ?string $signature, ?string $callbackUrl, SmsClientOptions $options)
    {
        parent::__construct($apiKey, $apiSecret, $signature, $callbackUrl, $options);
        $this->accessKey = JavaLang::subBeforeLastSpace($apiKey);
        $this->sender = JavaLang::subAfterLastSpace($apiKey);
    }

    public function sendSms(int $logId, string $mobile, string $apiTemplateId, array $params): array
    {
        $paras = '[' . implode(',', array_map(static fn(array $param): string => StringUtils::quote(NotifyJson::javaString($param[1])), $params)) . ']';
        $body = self::append('from=', $this->sender)
            . self::append('&to=', $mobile)
            . self::append('&templateId=', $apiTemplateId)
            . self::append('&templateParas=', $paras)
            . self::append('&statusCallback=', $this->callbackUrl)
            . self::append('&extend=', (string) $logId);
        $response = $this->request('/sms/batchSendSms/v1/', 'POST', $body);

        if (!$response->containsKey('result')) {
            // 例如说：密钥不正确
            return SmsResults::send(false, $response->strOf('code'), $response->strOf('description'));
        }
        $results = $response->get('result')?->array();
        if ($results === null) {
            throw JavaError::nullPointer('Cannot invoke "cn.hutool.json.JSONArray.getJSONObject(int)" because the return value of "cn.hutool.json.JSONObject.getJSONArray(String)" is null');
        }
        $sendResult = $results->objectAt(0);
        if ($sendResult === null) {
            throw JavaError::nullPointer('Cannot invoke "cn.hutool.json.JSONObject.getStr(Object)" because "sendResult" is null');
        }

        return SmsResults::send($response->strOf('code') === '000000', $sendResult->strOf('status'), null, null, $sendResult->strOf('smsMsgId'));
    }

    public function parseReceiveStatus(string $text): array
    {
        $params = JavaLang::decodeParamMap($text);
        $status = $params['status'] ?? null;
        // 按 Java 的求值顺序：updateTime（Instant.parse）先于 extend（Long.valueOf）
        $updateTime = JavaLang::parseInstantUtc($params['updateTime'] ?? null);
        $logId = JavaLang::parseInteger($params['extend'] ?? null, 64);

        return [SmsResults::receive(
            $status === 'DELIVRD',
            $status,
            $params['statusDesc'] ?? null,
            $params['to'] ?? null,
            JavaLang::placeWallClock($updateTime, $this->options->zone),
            $params['smsMsgId'] ?? null,
            $logId,
        )];
    }

    /**
     * 华为的模板查询与发送是两套密钥，Java 不请求渠道，只校验「模板编号 sender」的格式。
     */
    public function getSmsTemplate(string $apiTemplateId): array
    {
        if (JavaLang::splitSpaceLength($apiTemplateId) !== 2) {
            throw JavaError::illegalArgument('格式不正确，需要满足：apiTemplateId sender');
        }

        return SmsResults::template($apiTemplateId, null, SmsTemplateAuditStatus::SUCCESS, null);
    }

    /**
     * HuaweiSmsClient#appendToBody：值为 null 或空串时整段（含前面的 &）都不写。
     */
    private static function append(string $key, ?string $value): string
    {
        return $value === null || $value === '' ? '' : $key . JavaLang::urlEncode($value);
    }

    private function request(string $uri, string $method, string $body): JVal
    {
        $sdkDate = $this->utc('Ymd\THis\Z');
        $canonicalHeaders = "content-type:application/x-www-form-urlencoded\nhost:" . self::HOST . "\nx-sdk-date:" . $sdkDate . "\n";
        $canonicalRequest = $method . "\n" . $uri . "\n\n" . $canonicalHeaders . "\n" . self::SIGNED_HEADERS . "\n" . hash('sha256', $body);
        $stringToSign = "SDK-HMAC-SHA256\n" . $sdkDate . "\n" . hash('sha256', $canonicalRequest);
        $signature = self::hmacHex($this->apiSecret, $stringToSign);
        $headers = [
            ['Content-Type', 'application/x-www-form-urlencoded'],
            ['X-Sdk-Date', $sdkDate],
            ['Authorization', 'SDK-HMAC-SHA256 Access=' . $this->accessKey . ', SignedHeaders=' . self::SIGNED_HEADERS . ', Signature=' . $signature],
        ];

        return $this->requestObject($method, self::URL, self::HOST, $headers, $body);
    }
}
