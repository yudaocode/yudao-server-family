<?php

declare(strict_types=1);

namespace app\framework\websocket\workerman;

use app\framework\common\exception\GlobalErrorCode;
use app\framework\common\exception\ServiceException;
use app\framework\security\Authorization;
use app\framework\security\LoginUser;
use app\framework\security\SecurityBackend;
use app\framework\sse\enums\SseCloseReason;
use app\framework\sse\SseEncoder;
use app\framework\web\json\Json;
use app\framework\web\json\JsonBody;
use app\framework\websocket\message_bus\channel\PushMessage;
use app\framework\websocket\WebSocketFrames;
use app\framework\websocket\WebSocketHandshake;
use app\framework\websocket\WebSocketMessageListener;
use app\framework\websocket\WebSocketMessageSender;
use app\framework\websocket\WebSocketProtocolException;
use app\framework\websocket\WebSocketReader;
use Psr\Log\LoggerInterface;
use Workerman\Connection\TcpConnection;
use Workerman\Timer;

/**
 * 单机推送网关：在一个 Workerman Worker 里持有本机的 WebSocket（`/infra/ws`）与 SSE（`/infra/sse/connect`、
 * `/infra/sse/close`）长连接，接收 Channel 转来的 PushMessage 并按 Java 的租户、用户规则投递。
 *
 * 处理顺序同 Java：先按令牌认证（Authorization 请求头优先，再取 token 参数；无效令牌按匿名），
 * - `/infra/ws`：WebSocket 关闭时同没有登记的地址；没有登录用户时不升级（LoginUserHandshakeInterceptor 返回 false：HTTP 200、无响应体），再按
 *   WebSocketHandshake 的顺序校验，升级后同用户同 clientId 同租户的旧连接以 4001 REPLACED 关闭；
 * - `/infra/sse/*`：未登录 401 结果；SSE 关闭时 404（没有 SseController）；方法不匹配 405；之后同 Java SseController。
 *
 * 与 Java 的差异（php/AGENTS.md 第 13 节）：每隔 pushRecheckIntervalMillis 用建连时的令牌复核一次，令牌失效（登出、
 * 过期、刷新后作废）时 WebSocket 以 4401 TOKEN_INVALID 关闭、SSE 发 close TOKEN_INVALID 后结束；复核时数据库或 Redis
 * 故障只记警告、保留连接。Java 的 WebSocket 只在握手时校验，SSE 只在心跳时检查令牌到期时间。
 */
final class PushGateway implements WebSocketMessageSender
{
    private const string WS_PATH = '/infra/ws';
    private const string SSE_CONNECT_PATH = '/infra/sse/connect';
    private const string SSE_CLOSE_PATH = '/infra/sse/close';
    private const string CLIENT_ID_PATTERN = '/^[A-Za-z0-9_-]{1,64}\z/';
    /** 入站 WebSocket 消息上限。 */
    private const int MAX_MESSAGE_BYTES = 65536;

    /** Tomcat org.apache.tomcat.websocket.textBufferSize 默认值：文本消息解码后的字符上限 */
    private const int MAX_TEXT_CHARS = 8192;
    /** 每条连接的发送缓冲上限，超过时断开（Java ConcurrentWebSocketSessionDecorator 是 100 KB 缓冲、5 秒超时）。 */
    private const int MAX_SEND_BUFFER_BYTES = 1048576;
    /** SSE 连接最长 30 分钟（Java emitterTimeout），到期结束、不发 close。 */
    private const int SSE_TIMEOUT_MILLIS = 1_800_000;
    /** 超过几个心跳周期写不出数据就断开（SseHeartbeatScheduler.ZOMBIE_HEARTBEAT_TIMES）。 */
    private const int ZOMBIE_HEARTBEAT_TIMES = 3;
    /**
     * 关闭时缓冲一直写不出去的等待秒数，取 Tomcat 默认值：HTTP（含 SSE）是 connectionTimeout；WebSocket 状态码 1000 是
     * BLOCKING_SEND_TIMEOUT，其它状态码是 ABNORMAL_SESSION_CLOSE_SEND_TIMEOUT。
     */
    private const float HTTP_CLOSE_TIMEOUT = 60;
    private const float WS_NORMAL_CLOSE_TIMEOUT = 20;
    private const float WS_ABNORMAL_CLOSE_TIMEOUT = 0.05;
    private const int WS_TOKEN_INVALID = 4401;

    /** @var array<int, GatewayConnection> TCP 连接编号 → 状态 */
    private array $connections = [];
    /** @var array<string, PushSession> */
    private array $webSockets = [];
    /** @var array<string, PushSession> connectionId → 会话 */
    private array $sseSessions = [];
    /** @var array<string, WebSocketMessageListener> */
    private array $listeners = [];

    /**
     * @param list<WebSocketMessageListener> $listeners
     */
    public function __construct(
        private readonly SecurityBackend $backend,
        private readonly LoggerInterface $logger,
        private readonly bool $sseEnabled,
        private readonly int $heartbeatMillis,
        private readonly int $recheckMillis,
        array $listeners,
        private readonly bool $webSocketBus = false,
        private readonly bool $webSocketEnabled = true,
    ) {
        foreach ($listeners as $listener) {
            $this->listeners[$listener->type()] = $listener;
        }
    }

    public function startTimers(): void
    {
        if ($this->sseEnabled) {
            Timer::add($this->heartbeatMillis / 1000, function (): void {
                $this->heartbeat();
            });
        }
        Timer::add($this->recheckMillis / 1000, function (): void {
            $this->recheck();
        });
    }

    public function onConnect(TcpConnection $connection): void
    {
        $connection->maxSendBufferSize = self::MAX_SEND_BUFFER_BYTES;
        $this->connections[$connection->id] = new GatewayConnection($connection);
    }

    public function onBufferFull(TcpConnection $connection): void
    {
        $this->logger->warning('连接发送缓冲已满，断开', ['connection' => $connection->id]);
        $connection->destroy();
    }

    public function onClose(TcpConnection $connection): void
    {
        $state = $this->connections[$connection->id] ?? null;
        unset($this->connections[$connection->id]);
        if ($state !== null) {
            $state->mode = GatewayConnection::CLOSED;
            $this->forget($state);
        }
    }

    public function onMessage(TcpConnection $connection, string $data): void
    {
        $state = $this->connections[$connection->id] ?? null;
        if ($state === null) {
            return;
        }
        switch ($state->mode) {
            case GatewayConnection::HTTP:
                $state->buffer .= $data;
                $this->readRequest($state);
                break;
            case GatewayConnection::WEBSOCKET:
                $this->readWebSocket($state, $data);
                break;
            default:
                // SSE 流与已关闭的连接不再读取客户端数据
                break;
        }
    }

    /**
     * Channel 转来的推送。
     */
    public function deliver(mixed $json): void
    {
        $message = PushMessage::fromJson($json);
        if ($message === null) {
            $this->logger->warning('丢弃格式不正确的推送消息');

            return;
        }
        if ($message->transport === PushMessage::TRANSPORT_WEBSOCKET) {
            $this->sendWebSocket($message->tenantId, $message->userType, $message->userId, $message->type, $message->content);

            return;
        }
        if (!$this->sseEnabled) {
            return;
        }
        $chunk = RawHttp::chunk(SseEncoder::message($message->type, $message->content, $message->eventId, $message->timestamp));
        foreach ($this->sseSessions as $session) {
            if ($session->matches($message->tenantId, $message->userType, $message->userId)) {
                $session->state->connection->send($chunk);
            }
        }
    }

    public function sendObject(?int $tenantId, int $userType, ?int $userId, string $type, mixed $content): void
    {
        if ($this->webSocketBus) {
            $message = PushMessage::create(PushMessage::TRANSPORT_WEBSOCKET, $tenantId, $userType, $userId, $type, Json::encode($content));
            \Channel\Client::publish(PushMessage::CHANNEL, $message->toJson());

            return;
        }
        $this->sendWebSocket($tenantId, $userType, $userId, $type, Json::encode($content));
    }

    /**
     * 停机（Worker 停止）：SSE 发 close SHUTDOWN 后结束，WebSocket 以 1001 关闭。
     */
    public function shutdown(): void
    {
        foreach ($this->sseSessions as $session) {
            $this->closeSse($session, SseCloseReason::SHUTDOWN);
        }
        foreach ($this->webSockets as $session) {
            $this->closeWebSocket($session->state, 1001, '');
        }
    }

    private function readRequest(GatewayConnection $state): void
    {
        try {
            $parsed = HttpHead::parse($state->buffer);
        } catch (\InvalidArgumentException) {
            $this->respond($state, RawHttp::response(strlen($state->buffer) > HttpHead::MAX_BYTES ? 431 : 400, [], ''));

            return;
        }
        if ($parsed === null) {
            return;
        }
        [$head, $length] = $parsed;
        $state->buffer = substr($state->buffer, $length);
        $token = self::obtainToken($head);
        try {
            $user = $this->authenticate($token);
        } catch (\Throwable $e) {
            $this->logger->error('网关认证失败', ['path' => $head->path, 'exception' => $e::class . ': ' . $e->getMessage()]);
            $error = GlobalErrorCode::internalServerError();
            $this->respond($state, RawHttp::json($error->code, null, $error->msg));

            return;
        }
        switch ($head->path) {
            case self::WS_PATH:
                if ($this->webSocketEnabled) {
                    $this->handshake($state, $head, $user, $token);
                } else {
                    $this->notFound($state, $head, $user);
                }
                break;
            case self::SSE_CONNECT_PATH:
                $this->sseConnect($state, $head, $user, $token);
                break;
            case self::SSE_CLOSE_PATH:
                $this->sseClose($state, $head, $user);
                break;
            default:
                $this->notFound($state, $head, $user);
        }
        if ($state->mode === GatewayConnection::WEBSOCKET && $state->buffer !== '') {
            $rest = $state->buffer;
            $state->buffer = '';
            $this->readWebSocket($state, $rest);
        }
    }

    private function authenticate(string $token): ?LoginUser
    {
        if ($token === '') {
            return null;
        }
        try {
            return $this->backend->checkAccessToken($token);
        } catch (ServiceException) {
            return null;
        }
    }

    private static function obtainToken(HttpHead $head): string
    {
        $header = $head->header(Authorization::TOKEN_HEADER);
        $parameter = $header === '' ? ($head->queryParams()->first(Authorization::TOKEN_PARAMETER) ?? '') : '';

        return Authorization::obtain($header, $parameter);
    }

    private function handshake(GatewayConnection $state, HttpHead $head, ?LoginUser $user, string $token): void
    {
        if ($user === null) {
            $this->respond($state, RawHttp::response(200, [], ''));

            return;
        }
        $rejected = WebSocketHandshake::reject(
            $head->method,
            $head->header('Upgrade'),
            $head->headerAll('Connection'),
            $head->header('Sec-WebSocket-Version'),
            $head->header('Sec-WebSocket-Key'),
        );
        if ($rejected !== null) {
            [$status, $headers, $body] = $rejected;
            $this->respond($state, RawHttp::response($status, $headers, $body));

            return;
        }
        // LoginUserHandshakeInterceptor 用 ServletRequest#getParameter：只取第一个值，不回退 `clientId[]`
        $clientId = $head->queryParams()->first('clientId');
        if ($clientId !== null && preg_match(self::CLIENT_ID_PATTERN, $clientId) !== 1) {
            $clientId = null;
        }
        $state->connection->send(RawHttp::head(101, [
            'Upgrade' => 'websocket',
            'Connection' => 'upgrade',
            'Sec-WebSocket-Accept' => WebSocketHandshake::accept($head->header('Sec-WebSocket-Key')),
        ]));
        $state->mode = GatewayConnection::WEBSOCKET;
        $state->reader = new WebSocketReader(self::MAX_MESSAGE_BYTES, self::MAX_TEXT_CHARS);
        foreach ($this->webSockets as $old) {
            if ($old->sameClient($user, $clientId)) {
                $this->closeWebSocket($old->state, 4001, 'REPLACED');
            }
        }
        $session = new PushSession(PushMessage::newId(), $state, $user, $token, $clientId, self::nowMillis());
        $state->session = $session;
        $this->webSockets[$session->id] = $session;
        $this->logger->debug('WebSocket 已连接', ['userId' => $user->id, 'tenantId' => $user->tenantId]);
    }

    private function readWebSocket(GatewayConnection $state, string $data): void
    {
        $reader = $state->reader;
        $session = $state->session;
        if ($reader === null || $session === null) {
            return;
        }
        try {
            $messages = $reader->feed($data);
        } catch (WebSocketProtocolException $e) {
            $this->closeWebSocket($state, $e->closeCode, $e->getMessage());

            return;
        }
        foreach ($messages as ['opcode' => $opcode, 'payload' => $payload]) {
            if ($state->mode !== GatewayConnection::WEBSOCKET) {
                return;
            }
            switch ($opcode) {
                case WebSocketFrames::OP_PING:
                    $state->connection->send(WebSocketFrames::encode(WebSocketFrames::OP_PONG, $payload));
                    break;
                case WebSocketFrames::OP_PONG:
                    break;
                case WebSocketFrames::OP_CLOSE:
                    $this->forget($state);
                    $state->mode = GatewayConnection::CLOSED;
                    $code = substr($payload, 0, 2);
                    // 不带状态码时 Tomcat 按 1000 处理
                    $timeout = $code === '' || $code === "\x03\xe8" ? self::WS_NORMAL_CLOSE_TIMEOUT : self::WS_ABNORMAL_CLOSE_TIMEOUT;
                    $this->close($state->connection, WebSocketFrames::encode(WebSocketFrames::OP_CLOSE, $code), $timeout);

                    return;
                case WebSocketFrames::OP_BINARY:
                    // TextWebSocketHandler#handleBinaryMessage
                    $this->closeWebSocket($state, 1003, 'Binary messages not supported');

                    return;
                default:
                    $this->onText($session, $payload);
            }
        }
    }

    /**
     * JsonWebSocketMessageHandler：空消息忽略；恰为 ping 回 pong；其余按信封 {type, content} 分派给监听，
     * 解析失败、类型为空、没有监听、监听异常都只记日志。
     */
    private function onText(PushSession $session, string $payload): void
    {
        if ($payload === '') {
            return;
        }
        if ($payload === 'ping') {
            $session->state->connection->send(WebSocketFrames::text('pong'));

            return;
        }
        try {
            $envelope = json_decode($payload, false, 512, JSON_THROW_ON_ERROR);
            if (!$envelope instanceof \stdClass) {
                throw new \UnexpectedValueException('消息不是 JSON 对象');
            }
            $type = property_exists($envelope, 'type') ? JsonBody::convert('type', 'string', $envelope->type) : null;
            $content = property_exists($envelope, 'content') ? JsonBody::convert('content', 'string', $envelope->content) : null;
            if (!is_string($type) || $type === '') {
                throw new \UnexpectedValueException('消息类型为空');
            }
            $listener = $this->listeners[$type] ?? null;
            if ($listener === null) {
                $this->logger->warning('WebSocket 消息没有监听', ['type' => $type]);

                return;
            }
            $listener->onMessage($session->user, is_string($content) ? $content : null, $this);
        } catch (\Throwable $e) {
            $this->logger->warning('WebSocket 消息处理失败', [
                'userId' => $session->user->id,
                'exception' => $e::class . ': ' . $e->getMessage(),
            ]);
        }
    }

    private function sendWebSocket(?int $tenantId, int $userType, ?int $userId, string $type, string $content): void
    {
        $frame = WebSocketFrames::text(Json::encode(['type' => $type, 'content' => $content]));
        foreach ($this->webSockets as $session) {
            if ($session->matches($tenantId, $userType, $userId)) {
                $session->state->connection->send($frame);
            }
        }
    }

    private function sseConnect(GatewayConnection $state, HttpHead $head, ?LoginUser $user, string $token): void
    {
        if ($this->rejectSse($state, $head, $user, 'GET') || $user === null) {
            return;
        }
        // SseController#connect 是 `@RequestParam(required = false) String clientId`：回退 `clientId[]`、多值逗号拼接
        $clientId = $head->queryParams()->optionalString('clientId');
        if ($clientId !== null && $clientId !== '' && preg_match(self::CLIENT_ID_PATTERN, $clientId) !== 1) {
            $this->respond($state, RawHttp::response(400, [], ''));

            return;
        }
        $clientId = $clientId === '' ? null : $clientId;
        foreach ($this->sseSessions as $old) {
            if ($old->sameClient($user, $clientId)) {
                $this->closeSse($old, SseCloseReason::REPLACED);
            }
        }
        $now = self::nowMillis();
        $session = new PushSession('sse:' . PushMessage::newId(), $state, $user, $token, $clientId, $now);
        $state->mode = GatewayConnection::SSE;
        $state->session = $session;
        $this->sseSessions[$session->id] = $session;
        $state->connection->send(RawHttp::head(200, [
            'Content-Type' => 'text/event-stream;charset=UTF-8',
            'Cache-Control' => 'no-cache, no-transform',
            'X-Accel-Buffering' => 'no',
            'Connection' => 'keep-alive',
            'Transfer-Encoding' => 'chunked',
        ]) . RawHttp::chunk(SseEncoder::connected($session->id, $this->heartbeatMillis, $now)));
        $this->logger->debug('SSE 已连接', ['userId' => $user->id, 'tenantId' => $user->tenantId]);
    }

    /**
     * Java SseController#close：不在本节点 false；连接的租户、用户类型、用户编号任一与登录用户不同 403；
     * 否则发 close CLIENT_CLOSE 后返回 true。
     */
    private function sseClose(GatewayConnection $state, HttpHead $head, ?LoginUser $user): void
    {
        if ($this->rejectSse($state, $head, $user, 'POST') || $user === null) {
            return;
        }
        // `@RequestParam("connectionId") String`：与 Spring 一致，`connectionId` 没有值时回退 `connectionId[]`
        $params = $head->queryParams();
        if ($params->requestValues('connectionId') === []) {
            $this->respond($state, RawHttp::json(400, null, '请求参数缺失:connectionId'));

            return;
        }
        $session = $this->sseSessions[(string) $params->optionalString('connectionId')] ?? null;
        if ($session === null) {
            $this->respond($state, RawHttp::json(0, false, ''));

            return;
        }
        if (!$session->sameUser($user)) {
            $forbidden = GlobalErrorCode::forbidden();
            $this->respond($state, RawHttp::json($forbidden->code, null, $forbidden->msg));

            return;
        }
        $this->closeSse($session, SseCloseReason::CLIENT_CLOSE);
        $this->respond($state, RawHttp::json(0, true, ''));
    }

    /**
     * SSE 接口在进入处理函数之前的拒绝：未登录 401、SSE 关闭时 404、方法不匹配 405。返回 true 表示已响应。
     */
    private function rejectSse(GatewayConnection $state, HttpHead $head, ?LoginUser $user, string $method): bool
    {
        if ($user === null) {
            $error = GlobalErrorCode::unauthorized();
            $this->respond($state, RawHttp::json($error->code, null, $error->msg));

            return true;
        }
        if (!$this->sseEnabled) {
            $this->respond($state, RawHttp::json(404, null, '请求地址不存在:' . ltrim($head->path, '/')));

            return true;
        }
        if ($head->method !== $method) {
            $this->respond($state, RawHttp::json(405, null, "请求方法不正确:Request method '" . $head->method . "' is not supported"));

            return true;
        }

        return false;
    }

    private function notFound(GatewayConnection $state, HttpHead $head, ?LoginUser $user): void
    {
        if ($user === null) {
            $error = GlobalErrorCode::unauthorized();
            $this->respond($state, RawHttp::json($error->code, null, $error->msg));

            return;
        }
        $this->respond($state, RawHttp::json(404, null, '请求地址不存在:' . ltrim($head->path, '/')));
    }

    /**
     * SseHeartbeatScheduler：令牌到期时间已过发 close TOKEN_INVALID；超过 30 分钟结束；超过 3 个心跳周期没有写出过
     * 数据时直接断开；否则发心跳注释。写失败时 Workerman 会断开连接，经 onClose 移除会话。
     */
    private function heartbeat(): void
    {
        $now = self::nowMillis();
        foreach ($this->sseSessions as $session) {
            $written = $session->state->connection->bytesWritten;
            if ($written !== $session->writtenBytes) {
                $session->writtenBytes = $written;
                $session->activeMillis = $now;
            }
            if ($now > Json::epochMillis($session->user->expiresTime)) {
                $this->closeSse($session, SseCloseReason::TOKEN_INVALID);
            } elseif ($now - $session->createdMillis >= self::SSE_TIMEOUT_MILLIS) {
                $this->endSse($session, '');
            } elseif ($now - $session->activeMillis > $this->heartbeatMillis * self::ZOMBIE_HEARTBEAT_TIMES) {
                $this->logger->warning('SSE 连接长时间写不出数据，断开', ['userId' => $session->user->id]);
                $session->state->connection->destroy();
            } else {
                $session->state->connection->send(RawHttp::chunk(SseEncoder::heartbeat($now)));
            }
        }
    }

    /**
     * 定期用建连时的令牌复核凭据（与 Java 的差异，见类注释）。
     */
    private function recheck(): void
    {
        foreach ([...array_values($this->webSockets), ...array_values($this->sseSessions)] as $session) {
            if ($session->state->mode === GatewayConnection::CLOSED) {
                continue;
            }
            try {
                $user = $this->backend->checkAccessToken($session->token);
            } catch (ServiceException) {
                $this->invalidate($session);
                continue;
            } catch (\Throwable $e) {
                $this->logger->warning('复核连接凭据失败，保留连接', ['exception' => $e::class . ': ' . $e->getMessage()]);
                continue;
            }
            if (!$session->sameUser($user)) {
                $this->invalidate($session);
                continue;
            }
            $session->user = $user;
        }
    }

    private function invalidate(PushSession $session): void
    {
        if ($session->state->mode === GatewayConnection::SSE) {
            $this->closeSse($session, SseCloseReason::TOKEN_INVALID);
        } else {
            $this->closeWebSocket($session->state, self::WS_TOKEN_INVALID, 'TOKEN_INVALID');
        }
    }

    private function closeWebSocket(GatewayConnection $state, int $code, string $reason): void
    {
        if ($state->mode === GatewayConnection::CLOSED) {
            return;
        }
        $this->forget($state);
        $state->mode = GatewayConnection::CLOSED;
        $frame = WebSocketFrames::close($code, $reason);
        if ($code === 1009) {
            // 仅凭帧头就能判定超限。此时立即断开会因未读完的 TCP 数据触发 RST，客户端收不到关闭帧。
            // CLOSED 状态丢弃剩余数据，等对端断开，最多保留一秒。
            $state->connection->send($frame);
            Timer::add(1, fn() => $this->close($state->connection, null, self::WS_ABNORMAL_CLOSE_TIMEOUT), [], false);

            return;
        }
        $this->close($state->connection, $frame, self::WS_ABNORMAL_CLOSE_TIMEOUT);
    }

    private function closeSse(PushSession $session, SseCloseReason $reason): void
    {
        $this->endSse($session, RawHttp::chunk(SseEncoder::close($reason)));
    }

    private function endSse(PushSession $session, string $last): void
    {
        $state = $session->state;
        if ($state->mode === GatewayConnection::CLOSED) {
            return;
        }
        $this->forget($state);
        $state->mode = GatewayConnection::CLOSED;
        $this->close($state->connection, $last . RawHttp::lastChunk(), self::HTTP_CLOSE_TIMEOUT);
    }

    private function respond(GatewayConnection $state, string $response): void
    {
        $state->mode = GatewayConnection::CLOSED;
        $this->close($state->connection, $response, self::HTTP_CLOSE_TIMEOUT);
    }

    /**
     * 写完缓冲里的数据再断开。Workerman 会一直等到写完，对端不读数据时连接不释放，所以连续 $timeout 秒
     * 一个字节都没写出去就直接断开；还在写出的继续等。
     */
    private function close(TcpConnection $connection, ?string $last, float $timeout): void
    {
        $connection->close($last);
        if ($connection->getStatus() === TcpConnection::STATUS_CLOSING) {
            $this->destroyWhenStalled($connection, $timeout);
        }
    }

    private function destroyWhenStalled(TcpConnection $connection, float $timeout): void
    {
        $written = $connection->bytesWritten;
        Timer::add($timeout, function () use ($connection, $timeout, $written): void {
            if ($connection->getStatus() !== TcpConnection::STATUS_CLOSING) {
                return;
            }
            if ($connection->bytesWritten !== $written) {
                $this->destroyWhenStalled($connection, $timeout);

                return;
            }
            $this->logger->warning('关闭连接时数据写不出去，直接断开', ['connection' => $connection->id]);
            $connection->destroy();
        }, [], false);
    }

    private function forget(GatewayConnection $state): void
    {
        $session = $state->session;
        if ($session === null) {
            return;
        }
        if (($this->webSockets[$session->id] ?? null) === $session) {
            unset($this->webSockets[$session->id]);
        }
        if (($this->sseSessions[$session->id] ?? null) === $session) {
            unset($this->sseSessions[$session->id]);
        }
    }

    private static function nowMillis(): int
    {
        return (int) floor(microtime(true) * 1000);
    }
}
