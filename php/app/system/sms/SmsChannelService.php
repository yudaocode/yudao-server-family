<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\common\exception\ServiceException;
use app\framework\web\PageParam;
use app\system\enums\ErrorCode;
use app\system\sms\client\SmsClient;
use app\system\sms\client\SmsClientOptions;
use app\system\sms\client\SmsClients;
use think\db\ConnectionInterface;

/**
 * 短信渠道（Java SmsChannelServiceImpl）与渠道客户端的创建（SmsClientFactoryImpl）。Java 按渠道编号缓存客户端（配置变化时
 * 刷新）；PHP 每次查库并新建客户端，经接口的结果相同（同 Go）。
 */
final class SmsChannelService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly SmsChannelRepository $repository,
        private readonly SmsTemplateRepository $templates,
        private readonly SmsClientOptions $clientOptions,
    ) {}

    /**
     * SmsChannelServiceImpl#createSmsChannel：请求里带 id 时照写（BeanUtils 同名复制）。
     */
    public function createSmsChannel(?int $operator, SmsChannelSaveReqVO $req): int
    {
        return $this->repository->insert($this->conn, [
            'id' => $req->id, 'signature' => $req->signature, 'code' => $req->code, 'status' => $req->status, 'remark' => $req->remark,
            'api_key' => $req->apiKey, 'api_secret' => $req->apiSecret, 'callback_url' => $req->callbackUrl,
        ], $operator);
    }

    /**
     * SmsChannelServiceImpl#updateSmsChannel：id 为 null 时查不到，报渠道不存在；null 字段不写。
     */
    public function updateSmsChannel(?int $operator, SmsChannelSaveReqVO $req): void
    {
        if ($req->id === null) {
            throw ServiceException::of(ErrorCode::smsChannelNotExists());
        }
        $this->validateSmsChannelExists($req->id);
        $values = ['signature' => $req->signature, 'code' => $req->code, 'status' => $req->status, 'api_key' => $req->apiKey];
        foreach (['remark' => $req->remark, 'api_secret' => $req->apiSecret, 'callback_url' => $req->callbackUrl] as $column => $value) {
            if ($value !== null) {
                $values[$column] = $value;
            }
        }
        $this->repository->updateById($this->conn, $req->id, $values, $operator);
    }

    /**
     * SmsChannelServiceImpl#deleteSmsChannel：先校验存在，再校验没有模板使用该渠道。
     */
    public function deleteSmsChannel(?int $operator, int $id): void
    {
        $this->validateSmsChannelExists($id);
        $this->validateChannelHasNoTemplate($id);
        $this->repository->deleteByIds($this->conn, [$id], $operator);
    }

    /**
     * SmsChannelServiceImpl#deleteSmsChannelList：不校验存在，逐个校验没有模板使用，再批量删除；空集合不删。
     *
     * @param list<int> $ids
     */
    public function deleteSmsChannelList(?int $operator, array $ids): void
    {
        foreach ($ids as $id) {
            $this->validateChannelHasNoTemplate($id);
        }
        $this->repository->deleteByIds($this->conn, $ids, $operator);
    }

    public function getSmsChannel(int $id): ?SmsChannelDO
    {
        return $this->repository->selectById($this->conn, $id);
    }

    /**
     * @return list<SmsChannelDO>
     */
    public function getSmsChannelList(): array
    {
        return $this->repository->selectList($this->conn);
    }

    /**
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<SmsChannelDO>}
     */
    public function getSmsChannelPage(PageParam $page, ?string $signature, ?int $status, array $createTime): array
    {
        return $this->repository->selectPage($this->conn, $page, $signature, $status, $createTime);
    }

    /**
     * SmsChannelServiceImpl#getSmsClient(id)：渠道不存在时 Java 空指针（这里抛 \RuntimeException）；配置不合法时抛
     * JavaError（SmsClients::create 的断言）。
     */
    public function clientOfChannel(int $channelId): SmsClient
    {
        $channel = $this->getSmsChannel($channelId);
        if ($channel === null) {
            throw new \RuntimeException('短信渠道 ' . $channelId . ' 不存在，无法创建客户端');
        }

        return SmsClients::create($channel->code, $channel->apiKey, $channel->apiSecret, $channel->signature, $channel->callbackUrl, $this->clientOptions);
    }

    /**
     * SmsClientFactoryImpl 构造时按渠道编码建的客户端（apiKey「default default」、apiSecret「default」），只用来解析回调。
     */
    public function clientOfCode(string $code): SmsClient
    {
        return SmsClients::create($code, 'default default', 'default', null, null, $this->clientOptions);
    }

    private function validateSmsChannelExists(int $id): void
    {
        if ($this->getSmsChannel($id) === null) {
            throw ServiceException::of(ErrorCode::smsChannelNotExists());
        }
    }

    private function validateChannelHasNoTemplate(int $channelId): void
    {
        if ($this->templates->countByChannelId($this->conn, $channelId) > 0) {
            throw ServiceException::of(ErrorCode::smsChannelHasChildren());
        }
    }
}
