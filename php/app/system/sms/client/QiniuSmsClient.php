<?php

declare(strict_types=1);

namespace app\system\sms\client;

use app\system\enums\SmsTemplateAuditStatus;

/**
 * 七牛云短信（Java QiniuSmsClient，HMAC-SHA1 的 URL 安全 Base64 签名）。
 */
final class QiniuSmsClient extends AbstractSmsClient
{
    private const string HOST = 'sms.qiniuapi.com';
    private const string URL = 'https://' . self::HOST;

    public function sendSms(int $logId, string $mobile, string $apiTemplateId, array $params): array
    {
        $response = $this->request('POST', '/v1/message/single', self::sendBody($apiTemplateId, $mobile, $logId, $params));
        $failure = $response->strOf('error');
        if ($failure !== null && $failure !== '') {
            return SmsResults::send(false, $failure, $response->strOf('message'), $response->strOf('request_id'));
        }

        return SmsResults::send($response->containsKey('message_id'), null, null, null, $response->strOf('message_id'));
    }

    /**
     * 七牛发送请求的 JSON（Hutool JSONUtil.toJsonStr(LinkedHashMap)）。parameters 是 CollStreamUtil.toMap 得到的 HashMap，
     * Hutool 按它的遍历顺序写出，值为 null 的键不写。
     *
     * @param list<array{0: string, 1: mixed}> $params
     */
    public static function sendBody(string $apiTemplateId, string $mobile, int $logId, array $params): string
    {
        $members = [];
        foreach (JavaMaps::hashMapOrder($params) as [$key, $value]) {
            $item = JVal::fromJava($value);
            if ($item->kind === JVal::NULL) {
                continue;
            }
            $members[] = HutoolJson::quote($key) . ':' . $item->hutoolJson(true);
        }

        return '{"template_id":' . HutoolJson::quote($apiTemplateId) . ',"mobile":' . HutoolJson::quote($mobile)
            . ',"parameters":{' . implode(',', $members) . '},"seq":' . HutoolJson::quote((string) $logId) . '}';
    }

    public function getSmsTemplate(string $apiTemplateId): array
    {
        $response = $this->request('GET', '/v1/template/' . $apiTemplateId, null);
        $id = $response->strOf('id');
        $content = $response->strOf('template');
        $audit = self::convertAuditStatus($response->strOf('audit_status'));

        return SmsResults::template($id, $content, $audit, $response->strOf('reject_reason'));
    }

    /**
     * QiniuSmsClient#convertSmsTemplateAuditStatus。未知状态的文案沿用 Java 里的 String.format("未知审核状态(%str)", status)：
     * `%s` 之后多出字面量 "tr"。
     */
    private static function convertAuditStatus(?string $status): int
    {
        return match ($status) {
            null => throw JavaError::nullPointer('Cannot invoke "String.hashCode()" because "<local2>" is null'),
            'passed' => SmsTemplateAuditStatus::SUCCESS,
            'reviewing' => SmsTemplateAuditStatus::CHECKING,
            'rejected' => SmsTemplateAuditStatus::FAIL,
            default => throw JavaError::illegalArgument('未知审核状态(' . $status . 'tr)'),
        };
    }

    public function parseReceiveStatus(string $text): array
    {
        $items = HutoolJson::parse($text, false)->arrayOf('items');
        $results = [];
        if ($items === null) {
            return $results;
        }
        foreach ($items->items as $element) {
            $item = self::castItem($element);
            $state = $item->strOf('status');
            $mobile = $item->strOf('mobile');
            // LocalDateTimeUtils.ofEpochSecond(statusObj.getLong("delivrd_at"))：null 拆箱抛 NullPointerException
            $delivered = $item->longOf('delivrd_at');
            if ($delivered === null) {
                throw JavaError::nullPointer('Cannot invoke "java.lang.Long.longValue()" because the return value of "cn.hutool.json.JSONObject.getLong(Object)" is null');
            }
            if ($delivered < -31557014167219200 || $delivered > 31556889864403199) {
                throw new JavaError('DateTimeException', 'Instant exceeds minimum or maximum instant');
            }
            $receiveTime = (new \DateTimeImmutable('@0'))->setTimestamp($delivered)->setTimezone($this->options->zone);
            $results[] = SmsResults::receive(
                $state === 'DELIVRD',
                null,
                $state,
                $mobile,
                $receiveTime,
                $item->strOf('message_id'),
                $item->longOf('seq'),
            );
        }

        return $results;
    }

    /**
     * QiniuSmsClient#request：body 为 null 表示没有请求体（GET）。
     */
    private function request(string $method, string $path, ?string $body): JVal
    {
        $signDate = $this->utc('Ymd\THis\Z');
        $headers = [
            ['HOST', self::HOST],
            ['Authorization', $this->sign($method, $path, $body ?? '', $signDate)],
            ['Content-Type', 'application/json'],
            ['X-Qiniu-Date', $signDate],
        ];

        return $this->requestObject($method, self::URL . $path, self::HOST, $headers, $body);
    }

    /**
     * QiniuSmsClient#getSignature：HMAC-SHA1 的 URL 安全 Base64（Hutool digestBase64(data, true) 不带填充）。
     */
    public function sign(string $method, string $path, string $body, string $signDate): string
    {
        $data = strtoupper($method) . ' ' . $path . "\nHost: " . self::HOST . "\nContent-Type: application/json\nX-Qiniu-Date: " . $signDate . "\n\n" . $body;
        $digest = hash_hmac('sha1', $data, $this->apiSecret, true);

        return 'Qiniu ' . $this->apiKey . ':' . rtrim(strtr(base64_encode($digest), '+/', '-_'), '=');
    }
}
