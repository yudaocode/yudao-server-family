<?php

declare(strict_types=1);

namespace app\system\sms\client;

/**
 * 渠道客户端（Java SmsClient）。模板参数是有序的 [键, 值] 列表（可重复），值是 Jackson 读到的 Object。
 */
interface SmsClient
{
    /**
     * 发送短信。抛出的异常对应 Java sendSms 抛出的异常（调用方记 EXCEPTION）。
     *
     * @param list<array{0: string, 1: mixed}> $params
     * @return array{success: bool, apiCode: ?string, apiMsg: ?string, apiRequestId: ?string, serialNo: ?string}
     */
    public function sendSms(int $logId, string $mobile, string $apiTemplateId, array $params): array;

    /**
     * 解析回调报文。抛出的异常对应 Java 解析时抛出的异常（回调按系统异常）。
     *
     * @return list<array{success: ?bool, errorCode: ?string, errorMsg: ?string, mobile: ?string, receiveTime: ?\DateTimeImmutable, serialNo: ?string, logId: ?int}>
     */
    public function parseReceiveStatus(string $text): array;

    /**
     * 查询渠道侧模板，null 表示不存在。
     *
     * @return array{id: ?string, content: ?string, auditStatus: ?int, auditReason: ?string}|null
     */
    public function getSmsTemplate(string $apiTemplateId): ?array;
}
