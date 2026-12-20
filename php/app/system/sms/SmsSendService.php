<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\common\enums\CommonStatus;
use app\framework\common\enums\UserType;
use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\AfterResponse;
use app\framework\web\PageParam;
use app\system\enums\ErrorCode;
use app\system\enums\SmsReceiveStatus;
use app\system\enums\SmsSendStatus;
use app\system\notify\NotifyJson;
use app\system\sms\client\ChannelException;
use app\system\sms\client\JavaError;
use Psr\Log\LoggerInterface;
use think\db\ConnectionInterface;

/**
 * 短信发送、日志与回调（Java SmsSendServiceImpl、SmsLogServiceImpl）。
 *
 * 发送在请求内校验并写日志：模板与渠道都开启时写 INIT 日志，渠道请求在响应发出之后执行（AfterResponse，对应 Java
 * SmsProducer → SmsSendConsumer 的异步发送），否则写 IGNORE 日志、不发送。
 */
final class SmsSendService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly SmsTemplateRepository $templates,
        private readonly SmsLogRepository $logs,
        private readonly SmsChannelService $channels,
        private readonly AfterResponse $afterResponse,
        private readonly YudaoConfig $config,
        private readonly LoggerInterface $logger,
    ) {}

    /**
     * SmsSendServiceImpl#sendSingleSmsToAdmin（SmsTemplateController#sendSms，userId 为 null，所以 mobile 为空时也查不到
     * 用户）。
     */
    public function sendSingleSmsToAdmin(?int $operator, string $mobile, string $templateCode, ?\stdClass $templateParams): int
    {
        return $this->sendSingleSms($operator, $mobile, null, UserType::ADMIN, $templateCode, $templateParams);
    }

    /**
     * SmsSendServiceImpl#sendSingleSms：校验模板 → 渠道 → 手机号 → 模板参数；模板与渠道都开启时写 INIT 日志并在响应后
     * 发送，否则写 IGNORE 日志。templateParams 为 null 而模板有参数时 Java 空指针，按系统异常。
     *
     * maskKey 非空时日志的正文与参数把该参数换成遮蔽值（认证验证码），渠道照常收到原值；Java 原样记录。日志的渠道编码取
     * 实际发送的渠道（Java 取模板上冗余的渠道编码，渠道改编码后两者不同）。
     */
    public function sendSingleSms(
        ?int $operator,
        string $mobile,
        ?int $userId,
        ?int $userType,
        string $templateCode,
        ?\stdClass $templateParams,
        ?string $maskKey = null,
    ): int {
        $template = $this->templates->selectByCode($this->conn, $templateCode);
        if ($template === null) {
            throw ServiceException::of(ErrorCode::smsSendTemplateNotExists());
        }
        $channel = $this->channels->getSmsChannel($template->channelId);
        if ($channel === null) {
            throw ServiceException::of(ErrorCode::smsChannelNotExists());
        }
        if ($mobile === '') {
            throw ServiceException::of(ErrorCode::smsSendMobileNotExists());
        }
        $params = self::buildTemplateParams($template, $templateParams);
        $isSend = $template->status === CommonStatus::ENABLE && $channel->status === CommonStatus::ENABLE;
        $logParams = $templateParams;
        if ($maskKey !== null && $templateParams !== null) {
            $logParams = clone $templateParams;
            $logParams->{$maskKey} = SmsConstants::MASKED_VALUE;
        }
        // templateParams 为 null 时不写该列（NOT_NULL 字段策略），由数据库报 template_params 没有默认值
        $logId = $this->logs->insert($this->conn, [
            'channel_id' => $template->channelId, 'channel_code' => $channel->code, 'template_id' => $template->id,
            'template_code' => $template->code, 'template_type' => $template->type,
            'template_content' => NotifyJson::formatContent($template->content, $logParams),
            'template_params' => $logParams === null ? null : NotifyJson::write($logParams),
            'api_template_id' => $template->apiTemplateId, 'mobile' => $mobile, 'user_id' => $userId, 'user_type' => $userType,
            'send_status' => $isSend ? SmsSendStatus::INIT : SmsSendStatus::IGNORE,
            'receive_status' => SmsReceiveStatus::INIT,
        ], $operator);
        if ($isSend) {
            $channelId = $template->channelId;
            $apiTemplateId = $template->apiTemplateId;
            $this->afterResponse->defer('doSendSms', function () use ($logId, $mobile, $channelId, $apiTemplateId, $params): void {
                $this->doSendSms($logId, $mobile, $channelId, $apiTemplateId, $params);
            });
        }

        return $logId;
    }

    /**
     * SmsSendServiceImpl#buildTemplateParams：按模板的参数名顺序（可重复）取值，值为 null 时报缺失。
     *
     * @return list<array{0: string, 1: mixed}>
     */
    public static function buildTemplateParams(SmsTemplateDO $template, ?\stdClass $templateParams): array
    {
        $keys = NotifyJson::decodeParams($template->params);
        if ($keys === null) {
            throw new \RuntimeException('短信模板 ' . $template->id . ' 的 params 为 null');
        }
        $params = [];
        foreach ($keys as $key) {
            if ($templateParams === null) {
                throw new \RuntimeException('短信模板 ' . $template->code . ' 有参数，templateParams 为 null');
            }
            // 历史数据里的 null 参数名：Map#get(null) 为 null，报「模板参数(null)缺失」
            if ($key === null) {
                throw ServiceException::of(ErrorCode::smsSendMobileTemplateParamMiss(), 'null');
            }
            $value = $templateParams->{$key} ?? null;
            if ($value === null) {
                throw ServiceException::of(ErrorCode::smsSendMobileTemplateParamMiss(), $key);
            }
            $params[] = [$key, $value];
        }

        return $params;
    }

    /**
     * SmsSendServiceImpl#doSendSms（SmsSendConsumer 异步执行）：建不出客户端（渠道已删除、配置不合法）时只记日志，短信
     * 日志停在 INIT（同 Java，异常在 try 之外）；发送出错记 EXCEPTION 与原因。
     *
     * @param list<array{0: string, 1: mixed}> $params
     */
    public function doSendSms(int $logId, string $mobile, int $channelId, string $apiTemplateId, array $params): void
    {
        try {
            $client = $this->channels->clientOfChannel($channelId);
        } catch (\Throwable $e) {
            $this->logger->error('[doSendSms][获得短信客户端失败]', ['logId' => $logId, 'channelId' => $channelId, 'error' => self::rootCauseMessage($e)]);

            return;
        }
        try {
            $result = $client->sendSms($logId, $mobile, $apiTemplateId, $params);
            $this->updateSmsSendResult($logId, $result['success'], $result['apiCode'], $result['apiMsg'], $result['apiRequestId'], $result['serialNo']);
        } catch (\Throwable $e) {
            $message = self::rootCauseMessage($e);
            $this->logger->error('[doSendSms][发送短信异常]', ['logId' => $logId, 'error' => $message]);
            try {
                $this->updateSmsSendResult($logId, false, 'EXCEPTION', $message, null, null);
            } catch (\Throwable $inner) {
                $this->logger->error('[doSendSms][记录发送异常失败]', ['logId' => $logId, 'exception' => $inner::class]);
            }
        }
    }

    /**
     * ExceptionUtil.getRootCauseMessage：带 Java 类名的错误为「类名: 消息」，渠道传输失败为固定文案；其它异常只取类名
     * （PDO 等异常的消息可能带 SQL 与参数）。
     */
    public static function rootCauseMessage(\Throwable $e): string
    {
        return $e instanceof JavaError || $e instanceof ChannelException ? $e->getMessage() : $e::class;
    }

    /**
     * SmsLogServiceImpl#updateSmsSendResult：updateById，null 字段不写。
     */
    private function updateSmsSendResult(int $logId, bool $success, ?string $apiSendCode, ?string $apiSendMsg, ?string $apiRequestId, ?string $apiSerialNo): void
    {
        $values = [
            'send_status' => $success ? SmsSendStatus::SUCCESS : SmsSendStatus::FAILURE,
            'send_time' => Db::formatTime($this->config->now()),
        ];
        foreach (['api_send_code' => $apiSendCode, 'api_send_msg' => $apiSendMsg, 'api_request_id' => $apiRequestId, 'api_serial_no' => $apiSerialNo] as $column => $value) {
            if ($value !== null) {
                $values[$column] = $value;
            }
        }
        $this->logs->updateById($this->conn, $logId, null, $values);
    }

    /**
     * SmsSendServiceImpl#receiveSmsStatus：按渠道编码的客户端解析回调，逐条更新接收结果，遇到错误即停止。只更新该渠道
     * 发出的日志（Java 只按日志编号或流水号，一个渠道的回调可以改写其它渠道的日志）。
     */
    public function receiveSmsStatus(string $channelCode, string $text): void
    {
        $client = $this->channels->clientOfCode($channelCode);
        foreach ($client->parseReceiveStatus($text) as $result) {
            $this->updateSmsReceiveResult($channelCode, $result);
        }
    }

    /**
     * SmsLogServiceImpl#updateSmsReceiveResult：报文没有日志编号（或为 0）时按流水号找日志（selectOne，找不到时跳过）；按
     * 编号更新，日志不存在时不报错。查找与更新都限定日志的渠道编码为回调的渠道。接收时间带小数秒写入，由 MySQL 按列精度
     * 四舍五入（同 Java、Go 经驱动写入的结果）。
     *
     * @param array{success: ?bool, errorCode: ?string, errorMsg: ?string, mobile: ?string, receiveTime: ?\DateTimeImmutable, serialNo: ?string, logId: ?int} $result
     */
    private function updateSmsReceiveResult(string $channelCode, array $result): void
    {
        $id = $result['logId'] ?? 0;
        if ($id === 0) {
            if ($result['serialNo'] === null) {
                return; // `api_serial_no = null` 匹配不到行
            }
            $id = $this->logs->selectIdBySerialNo($this->conn, $result['serialNo'], $channelCode);
            if ($id === null) {
                return;
            }
        }
        $values = ['receive_status' => $result['success'] === true ? SmsReceiveStatus::SUCCESS : SmsReceiveStatus::FAILURE];
        if ($result['receiveTime'] !== null) {
            $values['receive_time'] = $result['receiveTime']->setTimezone($this->config->zone())->format('Y-m-d H:i:s.u');
        }
        if ($result['errorCode'] !== null) {
            $values['api_receive_code'] = $result['errorCode'];
        }
        if ($result['errorMsg'] !== null) {
            $values['api_receive_msg'] = $result['errorMsg'];
        }
        $this->logs->updateById($this->conn, $id, $channelCode, $values);
    }

    public function getSmsLog(int $id): ?SmsLogDO
    {
        return $this->logs->selectById($this->conn, $id);
    }

    /**
     * @param array{channelId: ?int, templateId: ?int, mobile: ?string, sendStatus: ?int, sendTime: array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable}, receiveStatus: ?int, receiveTime: array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable}} $filter
     * @return array{0: int, 1: list<SmsLogDO>}
     */
    public function getSmsLogPage(PageParam $page, array $filter): array
    {
        return $this->logs->selectPage($this->conn, $page, $filter);
    }
}
