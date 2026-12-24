/**
 * `/infra/ws` 的握手与消息处理（WebSocketHttpRequestHandler、LoginUserHandshakeInterceptor、
 * WebSocketSessionHandlerDecorator、JsonWebSocketMessageHandler），WebSocket 协议由 ws 实现。
 *
 * 升级请求的走向：http.Server 只把路径恰为 `/infra/ws` 的升级请求交给 upgrade 事件（shouldUpgradeCallback，
 * 其余带 Upgrade 头的请求照常是普通请求）；upgrade 事件里为它建一个普通响应对象，交给 Express 走完同一条中间件链
 * （CORS、认证，令牌取自 Authorization 头或 token 参数），最后由 {@link WebSocketHub.middleware} 按 Spring 的顺序判断，
 * 握手失败时用这个响应对象写出状态码，成功时把套接字交给 ws 升级。
 */
import http, { type IncomingMessage, type Server, type ServerResponse } from 'node:http';
import type { Socket } from 'node:net';
import type { Duplex } from 'node:stream';

import type { NextFunction, Request, RequestHandler, Response } from 'express';
import { type RawData, type WebSocket, WebSocketServer } from 'ws';

import { getLogger } from '../config/logger.js';
import { type ConnectionCredential, connectionUserOf, isValidClientId, recheckCredential } from '../security/connection-user.js';
import { coerceField, decodeJsonBytes, requireObject } from '../web/json/json-decode.js';
import { originFormOf } from '../web/http-firewall.js';
import { obtainRequestAuthorization } from '../web/http-middleware.js';
import { parameter } from '../web/binding/params.js';
import { requestState } from '../web/request-state.js';
import { WebSocketSession, type WebSocketSessionManager } from './websocket-session.js';

const logger = getLogger('websocket');

/** 连接地址（yudao.websocket.path）：不在 /admin-api 下，不过租户守卫与 API 日志。 */
export const WEBSOCKET_PATH = '/infra/ws';
/** WebSocketFrameworkUtils.PARAMETER_CLIENT_ID。 */
const CLIENT_ID_PARAMETER = 'clientId';
/** Tomcat maxTextMessageBufferSize 默认 8192 个字符（UTF-16 码元）；TextWebSocketHandler 不支持分片消息，超出时 1009。 */
const MAX_TEXT_CHARS = 8192;
/** 读取的字节上限：之内的文本按解码后的 UTF-16 码元数判断，超出时由 ws 以 1009 关闭、不带原因（同 Go）。 */
const MAX_FRAME_BYTES = 64 * 1024;
/** Tomcat 支持的协议版本（AbstractHandshakeHandler#getSupportedVersions）。 */
const SUPPORTED_VERSION = '13';
/** Tomcat 10.1.55 LocalStrings 里的关闭原因。 */
const REASON_TEXT_TOO_BIG =
  'The decoded text message was too big for the output buffer and the endpoint does not support partial messages';
const REASON_INVALID_UTF8 =
  'A WebSocket text frame was received that could not be decoded to UTF-8 because it contained invalid byte sequences';
const REASON_BINARY_REFUSED = 'Binary messages not supported';
/** WebSocketSessionHandlerDecorator.CLOSE_STATUS_REPLACED。 */
export const CLOSE_REPLACED = 4001;
/** 凭据复核失效时的关闭码（与 Rust 相同），Java 没有这一步。 */
export const CLOSE_TOKEN_INVALID = 4401;
const CLOSE_GOING_AWAY = 1001;
const CLOSE_UNSUPPORTED_DATA = 1003;
const CLOSE_INVALID_PAYLOAD = 1007;
const CLOSE_MESSAGE_TOO_BIG = 1009;

/** 按消息类型处理客户端发来的消息（WebSocketMessageListener）。content 是信封里 content 的原文（字符串或 null）。 */
export interface WebSocketListener {
  readonly type: string;
  onMessage(session: WebSocketSession, content: string | null): Promise<void> | void;
}

interface UpgradeContext {
  readonly socket: Duplex;
  readonly head: Buffer;
  upgraded: boolean;
}

const upgradeContexts = new WeakMap<IncomingMessage, UpgradeContext>();
const UTF8 = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });

export interface WebSocketHubOptions {
  /** 复核会话凭据的间隔（毫秒）。 */
  readonly credentialCheckIntervalMs: number;
}

export class WebSocketHub {
  private readonly listeners = new Map<string, WebSocketListener>();
  private readonly server: WebSocketServer;
  /** CORS 等中间件写在响应对象上的头，随 101 响应带出。 */
  private readonly extraHeaders = new WeakMap<IncomingMessage, string[]>();
  private nextId = 0;
  private recheckTimer: NodeJS.Timeout | null = null;
  private stopped = false;

  constructor(
    private readonly manager: WebSocketSessionManager,
    listeners: readonly WebSocketListener[],
    private readonly options: WebSocketHubOptions,
  ) {
    // 同一类型有多个监听时后登记的生效（Java 按类型放进 HashMap）
    for (const listener of listeners) {
      this.listeners.set(listener.type, listener);
    }
    this.server = new WebSocketServer({
      noServer: true,
      clientTracking: false,
      maxPayload: MAX_FRAME_BYTES,
      // UTF-8 由这里校验，以便按 Tomcat 的原因关闭
      skipUTF8Validation: true,
      // Tomcat 支持 permessage-deflate，客户端请求时协商；两端都不保留压缩上下文
      perMessageDeflate: { serverNoContextTakeover: true, clientNoContextTakeover: true },
    });
    this.server.on('headers', (headers: string[], request: IncomingMessage) => {
      headers.push(...(this.extraHeaders.get(request) ?? []));
    });
  }

  /**
   * 接到 http.Server 上：路径恰为 `/infra/ws` 的升级请求进入 upgrade 事件，交给 Express（app）处理；开始定期复核凭据。
   */
  attach(server: Server, app: (request: IncomingMessage, response: ServerResponse) => void): void {
    (server as Server & { shouldUpgradeCallback: (request: IncomingMessage) => boolean }).shouldUpgradeCallback = (request) =>
      originFormOf(request)?.split('?')[0] === WEBSOCKET_PATH;
    server.on('upgrade', (request: IncomingMessage, socket: Duplex, head: Buffer) => {
      socket.on('error', (error) => logger.debug({ err: error }, 'WebSocket 握手连接出错'));
      const context: UpgradeContext = { socket, head, upgraded: false };
      upgradeContexts.set(request, context);
      const response = new http.ServerResponse(request);
      // 升级请求的解析器已经交出套接字，握手失败的响应写完后关闭连接
      response.shouldKeepAlive = false;
      response.assignSocket(socket as Socket);
      response.on('finish', () => {
        if (!context.upgraded) {
          response.detachSocket(socket as Socket);
          socket.end();
        }
      });
      app(request, response);
    });
    this.scheduleRecheck();
  }

  /** 握手处理：放在认证中间件之后、Nest 路由之前。 */
  middleware(): RequestHandler {
    return (request: Request, response: Response, next: NextFunction) => {
      if (request.path !== WEBSOCKET_PATH) {
        next();
        return;
      }
      this.handshake(request, response);
    };
  }

  /**
   * 依 Java 的顺序：LoginUserHandshakeInterceptor 取不到登录用户时不升级（拦截器返回 false，响应 200、无响应体）；
   * 之后按 Spring 6.2.19 AbstractHandshakeHandler#doHandshake 校验方法、Upgrade、Connection、Sec-WebSocket-Key 与版本。
   */
  private handshake(request: Request, response: Response): void {
    const state = requestState(request);
    const user = state.loginUser;
    if (user === null) {
      writeStatus(response, 200, '');
      return;
    }
    const failure = handshakeFailure(request);
    if (failure !== null) {
      for (const [name, value] of failure.headers) {
        response.setHeader(name, value);
      }
      writeStatus(response, failure.status, failure.body);
      return;
    }
    const context = upgradeContexts.get(request);
    if (context === undefined || this.stopped) {
      // 校验都通过的请求一定是升级请求（解析器按 Connection: upgrade 与 Upgrade 头判定）；停止服务后不再接受
      writeStatus(response, context === undefined ? 400 : 503, '');
      return;
    }
    const clientId = parameter(request, CLIENT_ID_PARAMETER);
    const credential: ConnectionCredential = { token: obtainRequestAuthorization(request), backend: state.backend };
    this.extraHeaders.set(request, headerLines(response));
    context.upgraded = true;
    response.detachSocket(context.socket as Socket);
    this.server.handleUpgrade(request, context.socket, context.head, (socket) => {
      this.open(socket, new WebSocketSession(
        (this.nextId++).toString(16),
        socket,
        connectionUserOf(user),
        credential,
        isValidClientId(clientId) ? clientId : null,
      ));
    });
  }

  private open(socket: WebSocket, session: WebSocketSession): void {
    this.closeReplaced(session);
    this.manager.addSession(session);
    socket.on('message', (data: RawData, isBinary: boolean) => this.receive(session, data, isBinary));
    socket.on('close', () => this.manager.removeSession(session));
    socket.on('error', (error) => logger.debug({ err: error, session: session.id }, 'WebSocket 连接出错'));
    if (this.stopped) {
      session.close(CLOSE_GOING_AWAY, '');
    }
  }

  /** 同一用户、同一 clientId、同一租户的旧会话先移除，再以 4001 REPLACED 关闭。 */
  private closeReplaced(session: WebSocketSession): void {
    if (session.clientId === null) {
      return;
    }
    for (const old of this.manager.getSessionsByUser(session.user.userType, session.user.id)) {
      if (old.clientId !== session.clientId || old.user.tenantId !== session.user.tenantId) {
        continue;
      }
      this.manager.removeSession(old);
      old.close(CLOSE_REPLACED, 'REPLACED');
    }
  }

  private receive(session: WebSocketSession, data: RawData, isBinary: boolean): void {
    if (session.isClosing) {
      return;
    }
    if (isBinary) {
      // TextWebSocketHandler#handleBinaryMessage
      session.close(CLOSE_UNSUPPORTED_DATA, REASON_BINARY_REFUSED);
      return;
    }
    let text: string;
    try {
      text = UTF8.decode(toBuffer(data));
    } catch {
      session.close(CLOSE_INVALID_PAYLOAD, REASON_INVALID_UTF8);
      return;
    }
    if (text.length > MAX_TEXT_CHARS) {
      session.close(CLOSE_MESSAGE_TOO_BIG, REASON_TEXT_TOO_BIG);
      return;
    }
    void this.handleText(session, text);
  }

  /**
   * JsonWebSocketMessageHandler#handleTextMessage：空消息跳过；`ping` 回 `pong`；其余按 {type, content}（Jackson 规则）
   * 解析后交给同类型的监听。解析失败、类型为空、没有监听、监听出错都只记日志，连接保持、不回包。
   */
  private async handleText(session: WebSocketSession, text: string): Promise<void> {
    if (text === '') {
      return;
    }
    if (text === 'ping') {
      session.sendText('pong');
      return;
    }
    let type: string | null;
    let content: string | null;
    try {
      const envelope = requireObject(decodeJsonBytes(Buffer.from(text, 'utf8')));
      type = coerceField('string', envelope.type ?? null, 'type') as string | null;
      content = coerceField('string', envelope.content ?? null, 'content') as string | null;
    } catch (error) {
      logger.error({ err: error, session: session.id }, 'WebSocket 消息解析失败');
      return;
    }
    if (type === null || type === '') {
      logger.error({ session: session.id }, 'WebSocket 消息类型为空');
      return;
    }
    const listener = this.listeners.get(type);
    if (listener === undefined) {
      logger.error({ session: session.id, type }, 'WebSocket 消息没有对应的监听');
      return;
    }
    try {
      await listener.onMessage(session, content);
    } catch (error) {
      logger.error({ err: error, session: session.id, type }, 'WebSocket 消息处理异常');
    }
  }

  /** 定期复核全部会话的凭据：失效时移除并以 4401 TOKEN_INVALID 关闭；后端故障只记警告、保留会话。 */
  private scheduleRecheck(): void {
    if (this.stopped) {
      return;
    }
    this.recheckTimer = setTimeout(() => {
      void this.recheck().finally(() => this.scheduleRecheck());
    }, this.options.credentialCheckIntervalMs);
    this.recheckTimer.unref();
  }

  /** 复核一轮（单元测试直接调用）。 */
  async recheck(): Promise<void> {
    for (const session of this.manager.all()) {
      if (!session.isOpen) {
        continue;
      }
      const status = await recheckCredential(session.user, session.credential);
      if (status === 'invalid') {
        logger.info({ session: session.id }, 'WebSocket 会话的凭据已失效，关闭会话');
        this.manager.removeSession(session);
        session.close(CLOSE_TOKEN_INVALID, 'TOKEN_INVALID');
      } else if (status === 'unknown') {
        logger.warn({ session: session.id }, 'WebSocket 会话的凭据复核失败，保留会话');
      }
    }
  }

  /** 停止服务：不再接受握手，对全部会话发 1001，至多等 3 秒关闭握手完成，之后直接断开。 */
  async shutdown(): Promise<void> {
    this.stopped = true;
    if (this.recheckTimer !== null) {
      clearTimeout(this.recheckTimer);
      this.recheckTimer = null;
    }
    const sessions = this.manager.all();
    for (const session of sessions) {
      session.close(CLOSE_GOING_AWAY, '');
    }
    const deadline = Date.now() + 3000;
    while (sessions.some((session) => session.socket.readyState !== session.socket.CLOSED) && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    for (const session of sessions) {
      session.socket.terminate();
    }
  }
}

interface HandshakeFailure {
  readonly status: number;
  readonly body: string;
  readonly headers: ReadonlyArray<readonly [string, string]>;
}

/** AbstractHandshakeHandler#doHandshake 在升级之前的校验；全部通过时返回 null。 */
export function handshakeFailure(request: IncomingMessage): HandshakeFailure | null {
  if (request.method !== 'GET') {
    // Set.of(GET, CONNECT) 的迭代顺序随 JVM 而定，这里固定为 GET,CONNECT
    return { status: 405, body: '', headers: [['Allow', 'GET,CONNECT']] };
  }
  const upgrade = request.headers.upgrade;
  if (typeof upgrade !== 'string' || upgrade.toLowerCase() !== 'websocket') {
    return { status: 400, body: 'Can "Upgrade" only to "WebSocket".', headers: [] };
  }
  if (!connectionUpgrade(request.headers.connection)) {
    return { status: 400, body: '"Connection" must be "upgrade".', headers: [] };
  }
  if (request.headers['sec-websocket-key'] === undefined) {
    return { status: 400, body: '', headers: [] };
  }
  if (request.headers['sec-websocket-version'] !== SUPPORTED_VERSION) {
    return { status: 426, body: '', headers: [['Sec-WebSocket-Version', SUPPORTED_VERSION]] };
  }
  return null;
}

/** HttpHeaders#getConnection 按逗号拆分、去空白后，含 `Upgrade` 或 `upgrade`（区分大小写）。 */
function connectionUpgrade(value: string | undefined): boolean {
  return (value ?? '').split(',').some((token) => {
    const trimmed = token.trim();
    return trimmed === 'Upgrade' || trimmed === 'upgrade';
  });
}

/** 只写状态码与可选的纯文本（Spring 直接写响应体，不设 Content-Type）。 */
function writeStatus(response: Response, status: number, body: string): void {
  response.statusCode = status;
  response.removeHeader('Content-Type');
  response.end(body);
}

/** 响应对象上已有的头（CORS 等），写成 `名字: 值` 行；升级相关的头由 ws 写。 */
function headerLines(response: Response): string[] {
  const skip = new Set(['connection', 'upgrade', 'content-type', 'content-length', 'transfer-encoding']);
  const lines: string[] = [];
  for (const name of response.getHeaderNames()) {
    if (skip.has(name)) {
      continue;
    }
    const value = response.getHeader(name);
    for (const item of Array.isArray(value) ? value : [value]) {
      if (item !== undefined) {
        lines.push(`${name}: ${String(item)}`);
      }
    }
  }
  return lines;
}

function toBuffer(data: RawData): Buffer {
  if (Buffer.isBuffer(data)) {
    return data;
  }
  return Array.isArray(data) ? Buffer.concat(data) : Buffer.from(data);
}
