<?php

declare(strict_types=1);

namespace app\system\sms\client;

use app\framework\apilog\StringUtils;
use app\system\enums\SmsTemplateAuditStatus;
use app\system\notify\NotifyJson;

/**
 * 阿里云短信（Java AliyunSmsClient，ACS3-HMAC-SHA256）。
 */
final class AliyunSmsClient extends AbstractSmsClient
{
    private const string URL = 'https://dysmsapi.aliyuncs.com';
    private const string HOST = 'dysmsapi.aliyuncs.com';
    private const string VERSION = '2017-05-25';

    public function sendSms(int $logId, string $mobile, string $apiTemplateId, array $params): array
    {
        if ($this->signature === null || HutoolJson::isBlank($this->signature)) {
            throw JavaError::illegalArgument('短信签名不能为空');
        }
        // 模板参数：MapUtils.convertMap 得到的 LinkedHashMap，JsonUtils.toJsonString（Jackson）写出
        $members = array_map(
            static fn(array $entry): string => StringUtils::quote($entry[0]) . ':' . NotifyJson::write($entry[1]),
            JavaMaps::linkedMapOrder($params),
        );
        $response = $this->request('SendSms', [
            ['PhoneNumbers', $mobile],
            ['SignName', $this->signature],
            ['TemplateCode', $apiTemplateId],
            ['TemplateParam', '{' . implode(',', $members) . '}'],
            ['OutId', (string) $logId],
        ]);
        $code = $response->strOf('Code');

        return SmsResults::send($code === 'OK', $code, $response->strOf('Message'), $response->strOf('RequestId'), $response->strOf('BizId'));
    }

    public function parseReceiveStatus(string $text): array
    {
        $results = [];
        foreach (self::parseItemArray($text) as $item) {
            $results[] = SmsResults::receive(
                $item->booleanOf('success'),
                $item->strOf('err_code'),
                $item->strOf('err_msg'),
                $item->strOf('phone_number'),
                $this->receiveTime($item, 'report_time'),
                $item->strOf('biz_id'),
                $item->longOf('out_id'),
            );
        }

        return $results;
    }

    public function getSmsTemplate(string $apiTemplateId): ?array
    {
        $response = $this->request('GetSmsTemplate', [['TemplateCode', $apiTemplateId]]);
        if ($response->strOf('Code') !== 'OK') {
            return null;
        }
        $status = $response->integerOf('TemplateStatus');
        if ($status === null) {
            throw JavaError::nullPointer('Cannot invoke "java.lang.Integer.intValue()" because "templateStatus" is null');
        }
        $audit = match ($status) {
            0 => SmsTemplateAuditStatus::CHECKING,
            1 => SmsTemplateAuditStatus::SUCCESS,
            2 => SmsTemplateAuditStatus::FAIL,
            default => throw JavaError::illegalArgument('未知审核状态(' . $status . ')'),
        };

        return SmsResults::template($response->strOf('TemplateCode'), $response->strOf('TemplateContent'), $audit, $response->strOf('Reason'));
    }

    /**
     * AliyunSmsClient#request：空请求体，参数都在查询串里（RPC 接口）。
     *
     * @param list<array{0: string, 1: string}> $query
     */
    private function request(string $apiName, array $query): JVal
    {
        usort($query, static fn(array $a, array $b): int => strcmp($a[0], $b[0]));
        $queryString = implode('&', array_map(static fn(array $param): string => JavaLang::percentCode($param[0]) . '=' . JavaLang::percentCode($param[1]), $query));
        $hashedPayload = hash('sha256', '');
        // TreeMap 的键顺序：host、x-acs-action、x-acs-content-sha256、x-acs-date、x-acs-signature-nonce、x-acs-version
        $headers = [
            ['host', self::HOST],
            ['x-acs-action', $apiName],
            ['x-acs-content-sha256', $hashedPayload],
            ['x-acs-date', $this->utc('Y-m-d\TH:i:s\Z')],
            ['x-acs-signature-nonce', $this->uuid()],
            ['x-acs-version', self::VERSION],
        ];
        $canonicalHeaders = '';
        $signedNames = [];
        foreach ($headers as [$name, $value]) {
            $canonicalHeaders .= $name . ':' . JavaLang::trim($value) . "\n";
            $signedNames[] = $name;
        }
        $signedHeaders = implode(';', $signedNames);
        $canonicalRequest = "POST\n/\n" . $queryString . "\n" . $canonicalHeaders . "\n" . $signedHeaders . "\n" . $hashedPayload;
        $stringToSign = "ACS3-HMAC-SHA256\n" . hash('sha256', $canonicalRequest);
        $signature = self::hmacHex($this->apiSecret, $stringToSign);
        $headers[] = ['Authorization', 'ACS3-HMAC-SHA256 Credential=' . $this->apiKey . ', SignedHeaders=' . $signedHeaders . ', Signature=' . $signature];
        // Hutool 的 POST 默认表单类型
        $headers[] = ['Content-Type', 'application/x-www-form-urlencoded;charset=UTF-8'];

        return $this->requestObject('POST', self::URL . '?' . $queryString, self::HOST, $headers, '');
    }
}
