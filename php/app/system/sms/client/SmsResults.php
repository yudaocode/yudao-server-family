<?php

declare(strict_types=1);

namespace app\system\sms\client;

/**
 * 渠道客户端的返回值（Java SmsSendRespDTO、SmsReceiveRespDTO、SmsTemplateRespDTO），字段为 null 时为 null。
 */
final class SmsResults
{
    /**
     * @return array{success: bool, apiCode: ?string, apiMsg: ?string, apiRequestId: ?string, serialNo: ?string}
     */
    public static function send(bool $success, ?string $apiCode = null, ?string $apiMsg = null, ?string $apiRequestId = null, ?string $serialNo = null): array
    {
        return ['success' => $success, 'apiCode' => $apiCode, 'apiMsg' => $apiMsg, 'apiRequestId' => $apiRequestId, 'serialNo' => $serialNo];
    }

    /**
     * receiveTime 是 Java LocalDateTime 的墙上时间，放在服务配置的时区里。
     *
     * @return array{success: ?bool, errorCode: ?string, errorMsg: ?string, mobile: ?string, receiveTime: ?\DateTimeImmutable, serialNo: ?string, logId: ?int}
     */
    public static function receive(
        ?bool $success,
        ?string $errorCode,
        ?string $errorMsg,
        ?string $mobile,
        ?\DateTimeImmutable $receiveTime,
        ?string $serialNo,
        ?int $logId,
    ): array {
        return [
            'success' => $success, 'errorCode' => $errorCode, 'errorMsg' => $errorMsg, 'mobile' => $mobile,
            'receiveTime' => $receiveTime, 'serialNo' => $serialNo, 'logId' => $logId,
        ];
    }

    /**
     * @return array{id: ?string, content: ?string, auditStatus: ?int, auditReason: ?string}
     */
    public static function template(?string $id, ?string $content, ?int $auditStatus, ?string $auditReason): array
    {
        return ['id' => $id, 'content' => $content, 'auditStatus' => $auditStatus, 'auditReason' => $auditReason];
    }
}
