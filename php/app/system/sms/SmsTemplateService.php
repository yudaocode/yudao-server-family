<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\common\enums\CommonStatus;
use app\framework\common\exception\ServiceException;
use app\framework\web\PageParam;
use app\system\enums\ErrorCode;
use app\system\enums\SmsTemplateAuditStatus;
use app\system\notify\NotifyJson;
use app\system\sms\client\ChannelException;
use app\system\sms\client\JavaError;
use think\db\ConnectionInterface;

/**
 * 短信模板（Java SmsTemplateServiceImpl）。Java 按编码取模板时经 Redis 缓存（sms_template，修改、删除时清空）；PHP 每次
 * 查库（同 Go）。
 */
final class SmsTemplateService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly SmsTemplateRepository $repository,
        private readonly SmsChannelService $channels,
    ) {}

    /**
     * SmsTemplateServiceImpl#createSmsTemplate：校验渠道 → 编码唯一 → 渠道侧模板；参数名从内容解析，渠道编码取自渠道。
     */
    public function createSmsTemplate(?int $operator, SmsTemplateSaveReqVO $req): int
    {
        $channel = $this->validateSmsChannel($req->channelId);
        $this->validateSmsTemplateCodeDuplicate(null, $req->code);
        $this->validateApiTemplate($req->channelId, $req->apiTemplateId);

        return $this->repository->insert($this->conn, [
            'id' => $req->id, 'type' => $req->type, 'status' => $req->status, 'code' => $req->code, 'name' => $req->name,
            'content' => $req->content, 'params' => NotifyJson::encodeParams(NotifyJson::parseTemplateContentParams($req->content)),
            'remark' => $req->remark, 'api_template_id' => $req->apiTemplateId, 'channel_id' => $req->channelId,
            'channel_code' => $channel->code,
        ], $operator);
    }

    /**
     * SmsTemplateServiceImpl#updateSmsTemplate：校验存在 → 渠道 → 编码唯一 → 渠道侧模板；remark 为 null 时不写。
     */
    public function updateSmsTemplate(?int $operator, SmsTemplateSaveReqVO $req): void
    {
        if ($req->id === null) {
            throw ServiceException::of(ErrorCode::smsTemplateNotExists());
        }
        $this->validateSmsTemplateExists($req->id);
        $channel = $this->validateSmsChannel($req->channelId);
        $this->validateSmsTemplateCodeDuplicate($req->id, $req->code);
        $this->validateApiTemplate($req->channelId, $req->apiTemplateId);
        $values = [
            'type' => $req->type, 'status' => $req->status, 'code' => $req->code, 'name' => $req->name, 'content' => $req->content,
            'params' => NotifyJson::encodeParams(NotifyJson::parseTemplateContentParams($req->content)),
            'api_template_id' => $req->apiTemplateId, 'channel_id' => $req->channelId, 'channel_code' => $channel->code,
        ];
        if ($req->remark !== null) {
            $values['remark'] = $req->remark;
        }
        $this->repository->updateById($this->conn, $req->id, $values, $operator);
    }

    public function deleteSmsTemplate(?int $operator, int $id): void
    {
        $this->validateSmsTemplateExists($id);
        $this->repository->deleteByIds($this->conn, [$id], $operator);
    }

    /**
     * SmsTemplateServiceImpl#deleteSmsTemplateList：不校验存在，空集合不删。
     *
     * @param list<int> $ids
     */
    public function deleteSmsTemplateList(?int $operator, array $ids): void
    {
        $this->repository->deleteByIds($this->conn, $ids, $operator);
    }

    public function getSmsTemplate(int $id): ?SmsTemplateDO
    {
        return $this->repository->selectById($this->conn, $id);
    }

    /**
     * @param array{type: ?int, status: ?int, code: ?string, content: ?string, apiTemplateId: ?string, channelId: ?int, createTime: array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable}} $filter
     * @return array{0: int, 1: list<SmsTemplateDO>}
     */
    public function getSmsTemplatePage(PageParam $page, array $filter): array
    {
        return $this->repository->selectPage($this->conn, $page, $filter);
    }

    /**
     * @return list<SmsTemplateDO>
     */
    public function getSmsTemplateListByStatus(int $status): array
    {
        return $this->repository->selectListByStatus($this->conn, $status);
    }

    private function validateSmsTemplateExists(int $id): void
    {
        if ($this->getSmsTemplate($id) === null) {
            throw ServiceException::of(ErrorCode::smsTemplateNotExists());
        }
    }

    /**
     * SmsTemplateServiceImpl#validateSmsChannel：渠道不存在、或状态为关闭时报错。
     */
    private function validateSmsChannel(int $channelId): SmsChannelDO
    {
        $channel = $this->channels->getSmsChannel($channelId);
        if ($channel === null) {
            throw ServiceException::of(ErrorCode::smsChannelNotExists());
        }
        if ($channel->status === CommonStatus::DISABLE) {
            throw ServiceException::of(ErrorCode::smsChannelDisable());
        }

        return $channel;
    }

    /**
     * SmsTemplateServiceImpl#validateSmsTemplateCodeDuplicate（selectByCode 为 selectOne）。
     */
    private function validateSmsTemplateCodeDuplicate(?int $id, string $code): void
    {
        $found = $this->repository->selectByCode($this->conn, $code);
        if ($found !== null && ($id === null || $found->id !== $id)) {
            throw ServiceException::of(ErrorCode::smsTemplateCodeDuplicate(), $code);
        }
    }

    /**
     * SmsTemplateServiceImpl#validateApiTemplate：建客户端失败（渠道配置不合法）按系统异常；查询渠道侧模板失败报
     * 1_002_012_002（原因取 ExceptionUtil.getRootCauseMessage 的「类名: 消息」，传输失败为固定文案）；查不到、审核中、
     * 不通过分别报错，其它审核状态按系统异常（Assert.equals）。
     */
    private function validateApiTemplate(int $channelId, string $apiTemplateId): void
    {
        $client = $this->channels->clientOfChannel($channelId);
        try {
            $template = $client->getSmsTemplate($apiTemplateId);
        } catch (JavaError|ChannelException $e) {
            throw ServiceException::of(ErrorCode::smsTemplateApiError(), $e->getMessage());
        }
        if ($template === null) {
            throw ServiceException::of(ErrorCode::smsTemplateApiNotFound());
        }
        $status = $template['auditStatus'];
        if ($status === SmsTemplateAuditStatus::CHECKING) {
            throw ServiceException::of(ErrorCode::smsTemplateApiAuditChecking());
        }
        if ($status === SmsTemplateAuditStatus::FAIL) {
            throw ServiceException::of(ErrorCode::smsTemplateApiAuditFail(), $template['auditReason'] ?? 'null');
        }
        if ($status !== SmsTemplateAuditStatus::SUCCESS) {
            throw new \RuntimeException('短信模板(' . $apiTemplateId . ') 审核状态(' . ($status ?? 'null') . ') 不正确');
        }
    }
}
