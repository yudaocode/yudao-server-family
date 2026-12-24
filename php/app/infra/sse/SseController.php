<?php

declare(strict_types=1);

namespace app\infra\sse;

use app\framework\common\enums\UserType;
use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\sse\SseEncoder;
use app\framework\web\HttpRequest;
use app\framework\web\json\Json;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\framework\websocket\message_bus\channel\ChannelPublisher;
use app\framework\websocket\message_bus\channel\PushMessage;
use think\Response;

final class SseController
{
    private const string SSE_PATH = '/infra/sse';

    public function __construct(
        private readonly YudaoConfig $config,
        private readonly ChannelPublisher $publisher,
    ) {}

    /**
     * 获得 SSE 配置（只要求登录）。SSE 关闭时路径、心跳与重连间隔为 null。
     */
    #[ResponseVO('array{sseEnabled: bool, ssePath: ?string, sseHeartbeatInterval: ?int, sseRetryInterval: ?int, websocketEnabled: bool}')]
    public function getConfig(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);
        $enabled = $this->config->sseEnable;

        return Responses::success([
            'sseEnabled' => $enabled,
            'ssePath' => $enabled ? self::SSE_PATH : null,
            'sseHeartbeatInterval' => $enabled ? $this->config->sseHeartbeatIntervalMillis : null,
            'sseRetryInterval' => $enabled ? SseEncoder::RETRY_MILLIS : null,
            'websocketEnabled' => $this->config->webSocketEnable,
        ]);
    }

    /**
     * 发送 SSE 示例消息（infra:sse:send）：先校验请求体，再判定权限，SSE 关闭时 501。经 Channel 交给网关，
     * 指定 toUserId 时只发给该管理员，否则发给请求租户的全部管理员；返回 eventId。
     */
    #[RequestVO(SseDemoSendReqVO::class)]
    #[ResponseVO('string')]
    public function sendDemo(HttpRequest $request): Response
    {
        $req = SseDemoSendReqVO::fromJson($request->jsonBody());
        WebSecurity::tenantScope($request);
        if (!$this->config->sseEnable) {
            throw ServiceException::raw(501, 'SSE 未开启，请配置 yudao.sse.enable=true');
        }
        $user = WebSecurity::loginUser($request);
        assert($user !== null);
        $content = ['fromUserId' => $user->id, 'text' => $req->text, 'single' => $req->toUserId !== null];
        $message = PushMessage::create(
            PushMessage::TRANSPORT_SSE,
            $request->context()->tenantId,
            UserType::ADMIN,
            $req->toUserId,
            'demo-sse-test',
            Json::encode($content),
        );
        $this->publisher->publish($message);

        return Responses::success($message->eventId);
    }
}
