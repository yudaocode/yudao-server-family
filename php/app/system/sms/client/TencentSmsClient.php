<?php

declare(strict_types=1);

namespace app\system\sms\client;

use app\system\enums\SmsTemplateAuditStatus;
use app\system\notify\NotifyJson;

/**
 * 腾讯云短信（Java TencentSmsClient，TC3-HMAC-SHA256）。apiKey 为「secretId sdkAppId」。
 */
final class TencentSmsClient extends AbstractSmsClient
{
    private const string HOST = 'sms.tencentcloudapi.com';
    private const string VERSION = '2021-01-11';
    private const string REGION = 'ap-guangzhou';

    public readonly string $secretId;
    public readonly string $sdkAppId;

    public function __construct(string $apiKey, string $apiSecret, ?string $signature, ?string $callbackUrl, SmsClientOptions $options)
    {
        parent::__construct($apiKey, $apiSecret, $signature, $callbackUrl, $options);
        $this->secretId = JavaLang::subBeforeLastSpace($apiKey);
        $this->sdkAppId = JavaLang::subAfterLastSpace($apiKey);
    }

    public function sendSms(int $logId, string $mobile, string $apiTemplateId, array $params): array
    {
        // TreeMap 的键顺序；SignName 为 null 时 Hutool 不写该键；模板参数按 String.valueOf
        $body = '{"PhoneNumberSet":[' . HutoolJson::quote($mobile) . ']';
        if ($this->signature !== null) {
            $body .= ',"SignName":' . HutoolJson::quote($this->signature);
        }
        $body .= ',"SmsSdkAppId":' . HutoolJson::quote($this->sdkAppId) . ',"TemplateId":' . HutoolJson::quote($apiTemplateId)
            . ',"TemplateParamSet":[' . implode(',', array_map(static fn(array $param): string => HutoolJson::quote(NotifyJson::javaString($param[1])), $params)) . ']}';
        $response = $this->request('SendSms', $body);

        $responseResult = $response->objectOf('Response');
        if ($responseResult === null) {
            throw JavaError::nullPointer('Cannot invoke "cn.hutool.json.JSONObject.getJSONObject(String)" because "responseResult" is null');
        }
        $failure = $responseResult->objectOf('Error');
        if ($failure !== null) {
            return SmsResults::send(false, $failure->strOf('Code'), $failure->strOf('Message'), $responseResult->strOf('RequestId'));
        }
        $statuses = $responseResult->arrayOf('SendStatusSet');
        if ($statuses === null) {
            throw JavaError::nullPointer('Cannot invoke "cn.hutool.json.JSONArray.getJSONObject(int)" because the return value of "cn.hutool.json.JSONObject.getJSONArray(String)" is null');
        }
        $sendResult = $statuses->objectAt(0);
        if ($sendResult === null) {
            throw JavaError::nullPointer('Cannot invoke "cn.hutool.json.JSONObject.getStr(Object)" because "sendResult" is null');
        }

        return SmsResults::send($sendResult->strOf('Code') === 'Ok', null, $sendResult->strOf('Message'), $responseResult->strOf('RequestId'), $sendResult->strOf('SerialNo'));
    }

    public function parseReceiveStatus(string $text): array
    {
        $results = [];
        foreach (self::parseItemArray($text) as $item) {
            $results[] = SmsResults::receive(
                $item->strOf('report_status') === 'SUCCESS',
                $item->strOf('errmsg'),
                $item->strOf('description'),
                $item->strOf('mobile'),
                $this->receiveTime($item, 'user_receive_time'),
                $item->strOf('sid'),
                null,
            );
        }

        return $results;
    }

    public function getSmsTemplate(string $apiTemplateId): array
    {
        // Integer.valueOf(apiTemplateId) 先于请求执行
        $templateId = JavaLang::parseInteger($apiTemplateId, 32);
        $response = $this->request('DescribeSmsTemplateList', '{"International":0,"TemplateIdSet":[' . $templateId . ']}');

        $responseResult = $response->objectOf('Response');
        if ($responseResult === null) {
            throw JavaError::nullPointer('Cannot invoke "cn.hutool.json.JSONObject.getJSONArray(String)" because the return value of "cn.hutool.json.JSONObject.getJSONObject(String)" is null');
        }
        $statuses = $responseResult->arrayOf('DescribeTemplateStatusSet');
        if ($statuses === null) {
            throw JavaError::nullPointer('Cannot invoke "cn.hutool.json.JSONArray.getJSONObject(int)" because the return value of "cn.hutool.json.JSONObject.getJSONArray(String)" is null');
        }
        $statusResult = $statuses->objectAt(0);
        if ($statusResult === null) {
            throw JavaError::nullPointer('Cannot invoke "cn.hutool.json.JSONObject.get(Object)" because "statusResult" is null');
        }
        // 按 Java 的求值顺序：TemplateContent、StatusCode、ReviewReply
        $content = self::requiredText($statusResult, 'TemplateContent');
        $code = $statusResult->integerOf('StatusCode');
        if ($code === null) {
            throw JavaError::nullPointer('Cannot invoke "java.lang.Integer.intValue()" because the return value of "cn.hutool.json.JSONObject.getInt(Object)" is null');
        }
        $audit = match ($code) {
            1 => SmsTemplateAuditStatus::CHECKING,
            0 => SmsTemplateAuditStatus::SUCCESS,
            -1 => SmsTemplateAuditStatus::FAIL,
            default => throw JavaError::illegalArgument('未知审核状态(' . $code . ')'),
        };

        return SmsResults::template($apiTemplateId, $content, $audit, self::requiredText($statusResult, 'ReviewReply'));
    }

    /**
     * statusResult.get(key).toString()：缺少键抛 NullPointerException，值为 JSON null 时是 "null"。
     */
    private static function requiredText(JVal $object, string $key): string
    {
        $item = $object->get($key);
        if ($item === null) {
            throw JavaError::nullPointer('Cannot invoke "Object.toString()" because the return value of "cn.hutool.json.JSONObject.get(Object)" is null');
        }

        return $item->str() ?? 'null';
    }

    /**
     * TencentSmsClient#request（TC3-HMAC-SHA256）。
     */
    private function request(string $action, string $payload): JVal
    {
        $now = $this->now();
        $date = $this->utc('Y-m-d');
        $timestamp = (string) $now->getTimestamp();
        $canonicalHeaders = "content-type:application/json; charset=utf-8\nhost:" . self::HOST . "\nx-tc-action:" . strtolower($action) . "\n";
        $signedHeaders = 'content-type;host;x-tc-action';
        $canonicalRequest = "POST\n/\n\n" . $canonicalHeaders . "\n" . $signedHeaders . "\n" . hash('sha256', $payload);
        $credentialScope = $date . '/sms/tc3_request';
        $stringToSign = "TC3-HMAC-SHA256\n" . $timestamp . "\n" . $credentialScope . "\n" . hash('sha256', $canonicalRequest);
        $secretDate = hash_hmac('sha256', $date, 'TC3' . $this->apiSecret, true);
        $secretService = hash_hmac('sha256', 'sms', $secretDate, true);
        $secretSigning = hash_hmac('sha256', 'tc3_request', $secretService, true);
        $signature = hash_hmac('sha256', $stringToSign, $secretSigning);
        $headers = [
            ['Content-Type', 'application/json; charset=utf-8'],
            ['X-TC-Action', $action],
            ['X-TC-Timestamp', $timestamp],
            ['X-TC-Version', self::VERSION],
            ['X-TC-Region', self::REGION],
            ['Authorization', 'TC3-HMAC-SHA256 Credential=' . $this->secretId . '/' . $credentialScope . ', SignedHeaders=' . $signedHeaders . ', Signature=' . $signature],
        ];

        return $this->requestObject('POST', 'https://' . self::HOST, self::HOST, $headers, $payload);
    }
}
