<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\db\Db;
use app\framework\web\json\RawJson;
use app\system\enums\SmsScene;
use app\system\notify\NotifyJson;

/**
 * system_sms_log 的一行（Java SmsLogDO，@TenantIgnore）。template_params 列是 JSON 对象（JacksonTypeHandler），读取时
 * 才解析，不是对象时让读到该行的接口按系统异常。
 */
final readonly class SmsLogDO
{
    public function __construct(
        public int $id,
        public int $channelId,
        public string $channelCode,
        public int $templateId,
        public string $templateCode,
        public int $templateType,
        public string $templateContent,
        public ?string $templateParams,
        public string $apiTemplateId,
        public string $mobile,
        public ?int $userId,
        public ?int $userType,
        public int $sendStatus,
        public ?\DateTimeImmutable $sendTime,
        public ?string $apiSendCode,
        public ?string $apiSendMsg,
        public ?string $apiRequestId,
        public ?string $apiSerialNo,
        public int $receiveStatus,
        public ?\DateTimeImmutable $receiveTime,
        public ?string $apiReceiveCode,
        public ?string $apiReceiveMsg,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        $text = static fn(string $column): ?string => $row[$column] === null ? null : (string) $row[$column];
        $time = static fn(string $column): ?\DateTimeImmutable => Db::parseTime($text($column), $zone);

        return new self(
            (int) $row['id'],
            (int) $row['channel_id'],
            (string) $row['channel_code'],
            (int) $row['template_id'],
            (string) $row['template_code'],
            (int) $row['template_type'],
            (string) $row['template_content'],
            $text('template_params'),
            (string) $row['api_template_id'],
            (string) $row['mobile'],
            $row['user_id'] === null ? null : (int) $row['user_id'],
            $row['user_type'] === null ? null : (int) $row['user_type'],
            (int) $row['send_status'],
            $time('send_time'),
            $text('api_send_code'),
            $text('api_send_msg'),
            $text('api_request_id'),
            $text('api_serial_no'),
            (int) $row['receive_status'],
            $time('receive_time'),
            $text('api_receive_code'),
            $text('api_receive_msg'),
            $time('create_time'),
        );
    }

    /**
     * SmsLogRespVO：templateParams 按库里的 JSON 读回后再写出。认证验证码模板的日志读出时遮蔽验证码
     * （maskStoredCode），库里 Java 或旧版写入的明文不返回（同 Go）。
     *
     * @return array{
     *     id: int, channelId: int, channelCode: string, templateId: int, templateCode: string, templateType: int,
     *     templateContent: string, templateParams: ?RawJson, apiTemplateId: string, mobile: string, userId: ?int,
     *     userType: ?int, sendStatus: int, sendTime: ?\DateTimeImmutable, apiSendCode: ?string, apiSendMsg: ?string,
     *     apiRequestId: ?string, apiSerialNo: ?string, receiveStatus: int, receiveTime: ?\DateTimeImmutable,
     *     apiReceiveCode: ?string, apiReceiveMsg: ?string, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        [$params, $content] = self::maskStoredCode($this->templateCode, NotifyJson::decodeTemplateParams($this->templateParams), $this->templateContent);

        return [
            'id' => $this->id,
            'channelId' => $this->channelId,
            'channelCode' => $this->channelCode,
            'templateId' => $this->templateId,
            'templateCode' => $this->templateCode,
            'templateType' => $this->templateType,
            'templateContent' => $content,
            'templateParams' => $params === null ? null : new RawJson(NotifyJson::write($params)),
            'apiTemplateId' => $this->apiTemplateId,
            'mobile' => $this->mobile,
            'userId' => $this->userId,
            'userType' => $this->userType,
            'sendStatus' => $this->sendStatus,
            'sendTime' => $this->sendTime,
            'apiSendCode' => $this->apiSendCode,
            'apiSendMsg' => $this->apiSendMsg,
            'apiRequestId' => $this->apiRequestId,
            'apiSerialNo' => $this->apiSerialNo,
            'receiveStatus' => $this->receiveStatus,
            'receiveTime' => $this->receiveTime,
            'apiReceiveCode' => $this->apiReceiveCode,
            'apiReceiveMsg' => $this->apiReceiveMsg,
            'createTime' => $this->createTime,
        ];
    }

    /**
     * 认证验证码模板的日志：参数里的 code 换成遮蔽值，正文里出现的该值同样替换（宁可多遮）。其它模板、没有 code 参数时
     * 原样返回；不修改入参。
     *
     * @return array{0: ?\stdClass, 1: string}
     */
    public static function maskStoredCode(string $templateCode, ?\stdClass $params, string $content): array
    {
        if (!in_array($templateCode, SmsScene::TEMPLATE_CODES, true) || $params === null) {
            return [$params, $content];
        }
        $value = $params->{SmsConstants::CODE_PARAM} ?? null;
        if ($value === null) {
            return [$params, $content];
        }
        $text = NotifyJson::javaString($value);
        if ($text !== '' && $text !== SmsConstants::MASKED_VALUE) {
            $content = str_replace($text, SmsConstants::MASKED_VALUE, $content);
        }
        $masked = clone $params;
        $masked->{SmsConstants::CODE_PARAM} = SmsConstants::MASKED_VALUE;

        return [$masked, $content];
    }
}
