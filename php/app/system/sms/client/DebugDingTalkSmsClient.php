<?php

declare(strict_types=1);

namespace app\system\sms\client;

use app\framework\apilog\StringUtils;
use app\framework\db\Db;
use app\system\enums\SmsTemplateAuditStatus;
use app\system\notify\NotifyJson;

/**
 * 钉钉机器人模拟短信（Java DebugDingTalkSmsClient）：apiKey 为 access_token，apiSecret 为加签密钥。
 */
final class DebugDingTalkSmsClient extends AbstractSmsClient
{
    private const string HOST = 'oapi.dingtalk.com';

    public function sendSms(int $logId, string $mobile, string $apiTemplateId, array $params): array
    {
        // 请求地址：sign 不做 URL 编码，同 Java（String.format 直接拼接）
        $timestamp = (int) $this->now()->format('Uv');
        $sign = base64_encode(hash_hmac('sha256', $timestamp . "\n" . $this->apiSecret, $this->apiSecret, true));
        $url = 'https://' . self::HOST . '/robot/send?access_token=' . $this->apiKey . '&timestamp=' . $timestamp . '&sign=' . $sign;

        // 内容：模板参数是 LinkedHashMap#toString
        $pairs = array_map(
            static fn(array $entry): string => $entry[0] . '=' . NotifyJson::javaString($entry[1]),
            JavaMaps::linkedMapOrder($params),
        );
        $content = "【模拟短信】\n手机号：" . $mobile . "\n短信日志编号：" . $logId . "\n模板参数：{" . implode(', ', $pairs) . '}';
        // 请求体是 java.util.HashMap，Jackson 按它的遍历顺序写出
        $members = array_map(
            static fn(array $entry): string => StringUtils::quote($entry[0]) . ':' . $entry[1],
            JavaMaps::hashMapOrder([['msgtype', '"text"'], ['text', '{"content":' . StringUtils::quote($content) . '}']]),
        );
        $text = $this->roundTrip('POST', $url, self::HOST, [['Content-Type', 'application/json;charset=UTF-8']], '{' . implode(',', $members) . '}');

        // JsonUtils.parseObject(text, Map.class)：空串为 null，其余必须是 JSON 对象（或字面量 null）
        $errorCode = null;
        $errorMsg = null;
        if ($text !== '') {
            $response = self::parseMap($text);
            if ($response !== null) {
                $errorCode = self::mapGetStr($response, 'errcode');
                $errorMsg = self::mapGetStr($response, 'errorMsg');
            }
        }

        return SmsResults::send($errorCode === '0', $errorCode, $errorMsg, null, $this->uuid());
    }

    private static function parseMap(string $text): ?\stdClass
    {
        if (!Db::hasText($text)) {
            throw new ChannelException(ChannelException::NOT_JSON);
        }
        try {
            return NotifyJson::decodeTemplateParams($text);
        } catch (\Throwable) {
            throw new ChannelException(ChannelException::NOT_JSON);
        }
    }

    /**
     * Hutool MapUtil.getStr(map, key)：缺少键或值为 null 时是 null，其余是 Java 的 toString。
     */
    private static function mapGetStr(\stdClass $object, string $key): ?string
    {
        $value = $object->{$key} ?? null;

        return $value === null ? null : NotifyJson::javaString($value);
    }

    public function parseReceiveStatus(string $text): array
    {
        throw new JavaError('UnsupportedOperationException', '模拟短信客户端，暂时无需解析回调');
    }

    public function getSmsTemplate(string $apiTemplateId): array
    {
        return SmsResults::template($apiTemplateId, '', SmsTemplateAuditStatus::SUCCESS, '');
    }
}
