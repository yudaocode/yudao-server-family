/**
 * SMTP 投递（Hutool MailUtil.send → Angus Mail SMTPTransport 的可观察行为），按 Go system/mail/smtp.go 移植：连接（隐式
 * TLS 时握手）→ EHLO（失败时 HELO）→ 服务端支持时 STARTTLS → 服务端声明 AUTH 时认证（见 {@link pickAuth}）→ MAIL、RCPT
 * （收件、抄送、密送）、DATA → QUIT（失败不影响结果）。
 *
 * 每一步按账号的 timeout 限时（0 时 60 秒），整体不超过 10 分钟；取消信号触发时立即关闭连接。失败只给出本地阶段与归一化的
 * 原因（不含服务端回复原文与底层错误链），格式同 Go：`SMTP <阶段><原因>`。
 *
 * MAIL 命令不带 BODY=8BITMIME、SMTPUTF8 参数（JavaMail 默认 mail.smtp.allow8bitmime、mail.mime.allowutf8 都关闭；Go 的
 * net/smtp 在服务端声明这两个扩展时会加上）。正文是 Base64，地址经 Hutool isEmail 校验只有 ASCII，不需要这两个参数。
 */
import { randomBytes } from 'node:crypto';
import net from 'node:net';
import os from 'node:os';
import tls from 'node:tls';

import { addressList, addressText, subjectHeader } from './mail-header.js';

/** 发送的可替换项，零值即生产配置。 */
export interface SmtpOptions {
  /** TLS 信任的根证书，未指定时用 Node 内置的信任库。 */
  readonly ca?: string | Buffer | Array<string | Buffer>;
  /** EHLO 用的本机名，空时取主机名（取不到时为 localhost）。 */
  readonly localName?: string;
}

/** 发件账号（MailSendServiceImpl#buildMailAccount：总是开启认证）。 */
export interface SmtpAccount {
  readonly host: string;
  readonly port: number;
  readonly username: string;
  readonly password: string;
  /** 隐式 TLS（mail.smtp.ssl.enable）。 */
  readonly ssl: boolean;
  /** 服务端支持时升级（mail.smtp.starttls.enable，不强制）。 */
  readonly startTls: boolean;
  /** 每一步的时限（毫秒），0 时 60 秒。 */
  readonly timeoutMillis: number;
}

/** 一封邮件：密送只进 RCPT，不进邮件头。 */
export interface Envelope {
  readonly fromName: string;
  readonly from: string;
  readonly to: readonly string[];
  readonly cc: readonly string[];
  readonly bcc: readonly string[];
  readonly subject: string;
  readonly html: string;
  readonly date: Date;
}

/** 账号 timeout 为 0 时每一步的时限（Java 不限制，服务端不响应时后台线程一直挂起）。 */
export const DEFAULT_STEP_TIMEOUT_MS = 60_000;

/**
 * 一次发送（连接到 QUIT）的总时限，固定 10 分钟，不随账号 timeout 放大。Java 只有每次读写的时限，收件人很多或服务端每步
 * 都慢时总时长按往返次数累加；这里给后台发送设上限，到时关闭连接。管理接口把 timeout 限在 65535 毫秒内，库里原有或导入的
 * 账号可能更大，这时每一步的截止时间取单步时限与剩余总时限的较小值。
 */
export const MAX_SEND_DURATION_MS = 10 * 60_000;

/** 邮件已被接收后等 QUIT 应答的上限（不超过单步时限）。 */
const QUIT_TIMEOUT_MS = 5_000;

/** 读取服务端应答时缓冲的上限（超过按应答无法解析处理，避免异常的服务端占满内存）。 */
const MAX_REPLY_BUFFER = 1024 * 1024;

/** 邮件日志 send_message_id 列的宽度（varchar(255)）。 */
export const MESSAGE_ID_LIMIT = 255;

/** 发送失败：只有本地阶段与归一化的原因。 */
export class SmtpSendError extends Error {
  constructor(stage: string, reason: string) {
    super(`SMTP ${stage}${reason}`);
    this.name = 'SmtpSendError';
  }
}

/** 服务端的应答无法解析（textproto.ProtocolError）。 */
class ProtocolError extends Error {}

/** 服务端的应答码不是期望的（textproto.Error）。 */
class ReplyError extends Error {
  constructor(readonly code: number) {
    super(`SMTP 应答码 ${code}`);
  }
}

/** 认证过程中本地判定的失败，原因是固定文案。 */
class AuthError extends Error {}

/** 单步超时。 */
class StepTimeoutError extends Error {}

/** 连接被服务端关闭（读到 EOF）。 */
class ClosedError extends Error {}

const NO_MECHANISM = '服务器没有声明 LOGIN 或 PLAIN 认证';
const PLAIN_CHALLENGE = '服务器对 PLAIN 认证要求继续应答';
const LOGIN_EXTRA_REPLY = 'LOGIN 认证的应答次数过多';

/** OpenSSL 的证书校验错误码与 Node 的主机名校验错误码。 */
const CERT_ERROR_CODES = new Set([
  'UNABLE_TO_GET_ISSUER_CERT',
  'UNABLE_TO_GET_CRL',
  'UNABLE_TO_DECRYPT_CERT_SIGNATURE',
  'UNABLE_TO_DECRYPT_CRL_SIGNATURE',
  'UNABLE_TO_DECODE_ISSUER_PUBLIC_KEY',
  'CERT_SIGNATURE_FAILURE',
  'CRL_SIGNATURE_FAILURE',
  'CERT_NOT_YET_VALID',
  'CERT_HAS_EXPIRED',
  'CRL_NOT_YET_VALID',
  'CRL_HAS_EXPIRED',
  'ERROR_IN_CERT_NOT_BEFORE_FIELD',
  'ERROR_IN_CERT_NOT_AFTER_FIELD',
  'ERROR_IN_CRL_LAST_UPDATE_FIELD',
  'ERROR_IN_CRL_NEXT_UPDATE_FIELD',
  'DEPTH_ZERO_SELF_SIGNED_CERT',
  'SELF_SIGNED_CERT_IN_CHAIN',
  'UNABLE_TO_GET_ISSUER_CERT_LOCALLY',
  'UNABLE_TO_VERIFY_LEAF_SIGNATURE',
  'CERT_CHAIN_TOO_LONG',
  'CERT_REVOKED',
  'INVALID_CA',
  'PATH_LENGTH_EXCEEDED',
  'INVALID_PURPOSE',
  'CERT_UNTRUSTED',
  'CERT_REJECTED',
  'HOSTNAME_MISMATCH',
  'ERR_TLS_CERT_ALTNAME_INVALID',
]);

const DNS_ERROR_CODES = new Set(['ENOTFOUND', 'EAI_AGAIN', 'EAI_FAIL', 'EAI_NONAME', 'EAI_NODATA']);

function errorCode(error: unknown): string | undefined {
  if (error instanceof AggregateError && error.errors.length > 0) {
    return errorCode(error.errors[0]);
  }
  const code = (error as { code?: unknown } | null)?.code;
  return typeof code === 'string' ? code : undefined;
}

/** 把底层错误归一成「阶段 + 原因」（同 Go classify）。 */
function classify(stage: string, stepMs: number, error: unknown, dialing: boolean): SmtpSendError {
  const code = errorCode(error);
  if (error instanceof StepTimeoutError || code === 'ETIMEDOUT') {
    return new SmtpSendError(stage, `超时（${stepMs} 毫秒）`);
  }
  if (error instanceof ReplyError) {
    let kind = '服务器应答异常';
    if (Math.trunc(error.code / 100) === 4) {
      kind = '服务器暂时拒绝';
    } else if (Math.trunc(error.code / 100) === 5) {
      kind = '服务器永久拒绝';
    }
    return new SmtpSendError(stage, `失败：${kind}，应答码 ${error.code}`);
  }
  let reason = '网络错误';
  if (error instanceof AuthError) {
    reason = error.message;
  } else if (error instanceof ProtocolError) {
    reason = '服务器应答无法解析';
  } else if (code !== undefined && DNS_ERROR_CODES.has(code)) {
    reason = '无法解析服务器地址';
  } else if (code !== undefined && CERT_ERROR_CODES.has(code)) {
    reason = '服务器证书校验失败';
  } else if (code !== undefined && (code.startsWith('ERR_SSL_') || code.startsWith('ERR_TLS_'))) {
    reason = 'TLS 握手失败';
  } else if (code === 'ECONNREFUSED') {
    reason = '服务器拒绝连接';
  } else if (error instanceof ClosedError || code === 'ECONNRESET') {
    reason = '连接被服务器关闭';
  } else if (dialing) {
    reason = '无法连接服务器';
  }
  return new SmtpSendError(stage, `失败：${reason}`);
}

/** EHLO 用的本机名：指定值，否则取主机名（含空格、CR、LF 或取不到时为 localhost）。 */
export function localName(options: SmtpOptions): string {
  if (options.localName !== undefined && options.localName !== '') {
    return options.localName;
  }
  try {
    const name = os.hostname();
    if (name !== '' && !/[ \r\n]/.test(name)) {
      return name;
    }
  } catch {
    // 取不到主机名时用 localhost
  }
  return 'localhost';
}

/**
 * `<随机串@本机名>`：与 JavaMail UniqueValue#getUniqueMessageIDValue 一样取本机名（EHLO 用的同一个，Java 为
 * `<哈希.序号.毫秒@本机名>`）。本机名含字母、数字、`-`、`.` 以外的字符或总长超过 send_message_id 列宽时用 localhost，
 * 避免服务端已接收而写库失败。
 */
export function newMessageId(host: string): string {
  const id = randomBytes(16).toString('hex');
  const usable = /^[A-Za-z0-9.-]+$/.test(host) && `<${id}@${host}>`.length <= MESSAGE_ID_LIMIT;
  return `<${id}@${usable ? host : 'localhost'}>`;
}

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function pad(value: number, width = 2): string {
  return String(value).padStart(width, '0');
}

/** RFC 1123 带数值时区（Go time.RFC1123Z），按进程的本地时区。 */
export function rfc1123z(date: Date): string {
  const offset = -date.getTimezoneOffset();
  const sign = offset >= 0 ? '+' : '-';
  const abs = Math.abs(offset);
  return (
    `${DAYS[date.getDay()]}, ${pad(date.getDate())} ${MONTHS[date.getMonth()]} ${pad(date.getFullYear(), 4)} ` +
    `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())} ${sign}${pad(Math.trunc(abs / 60))}${pad(abs % 60)}`
  );
}

/**
 * 组装 MIME：multipart/mixed 里一段 UTF-8 的 text/html（Base64），对应 Hutool Mail 的 HTML 正文；主题与发件人名称按
 * RFC 2047 编码，From、To、Cc、Subject 按 JavaMail 的规则折行（mail-header.ts），密送不写进邮件头。
 */
export function buildMessage(env: Envelope, messageId: string): Buffer {
  const boundary = `----=_Part_${randomBytes(12).toString('hex')}`;
  const lines: string[] = [];
  const header = (name: string, value: string): void => {
    lines.push(`${name}: ${value}\r\n`);
  };
  header('Date', rfc1123z(env.date));
  header('From', addressList('From: '.length, [addressText(env.fromName, env.from)]));
  if (env.to.length > 0) {
    header('To', addressList('To: '.length, env.to));
  }
  if (env.cc.length > 0) {
    header('Cc', addressList('Cc: '.length, env.cc));
  }
  header('Message-ID', messageId);
  header('Subject', subjectHeader(env.subject));
  header('MIME-Version', '1.0');
  header('Content-Type', `multipart/mixed; \r\n\tboundary="${boundary}"`); // 与 Java 一样把 boundary 折到下一行
  lines.push(`\r\n--${boundary}\r\n`);
  header('Content-Type', 'text/html; charset=UTF-8');
  header('Content-Transfer-Encoding', 'base64');
  lines.push('\r\n');
  const encoded = Buffer.from(env.html, 'utf8').toString('base64');
  for (let i = 0; i < encoded.length; i += 76) {
    lines.push(`${encoded.slice(i, i + 76)}\r\n`);
  }
  lines.push(`--${boundary}--\r\n`);
  return Buffer.from(lines.join(''), 'utf8');
}

/** DATA 的点转义（textproto DotWriter）：行首的 `.` 再加一个，末尾不是换行时补 CRLF，最后写 `.` 行。 */
function dotStuff(data: Buffer): Buffer {
  const text = data.toString('latin1');
  let stuffed = text.replace(/(^|\n)\./g, '$1..');
  if (!stuffed.endsWith('\r\n')) {
    stuffed += '\r\n';
  }
  return Buffer.from(`${stuffed}.\r\n`, 'latin1');
}

/** 一条应答：应答码与（多行时用换行连接的）文本。 */
interface Reply {
  readonly code: number;
  readonly message: string;
}

/** 解析一行应答（textproto parseCodeLine）。 */
function parseCodeLine(line: string): { code: number; continued: boolean; message: string } {
  if (line.length < 4 || (line[3] !== ' ' && line[3] !== '-')) {
    throw new ProtocolError('short response');
  }
  const digits = line.slice(0, 3);
  if (!/^\d{3}$/.test(digits) || Number(digits) < 100) {
    throw new ProtocolError('invalid response code');
  }
  return { code: Number(digits), continued: line[3] === '-', message: line.slice(4) };
}

/** 应答码是否符合期望（textproto：一位数比较百位、两位数比较前两位、三位数完全相同、0 不检查）。 */
function codeMatches(code: number, expect: number): boolean {
  if (expect >= 1 && expect < 10) {
    return Math.trunc(code / 100) === expect;
  }
  if (expect >= 10 && expect < 100) {
    return Math.trunc(code / 10) === expect;
  }
  if (expect >= 100 && expect < 1000) {
    return code === expect;
  }
  return true;
}

/** 一条 SMTP 连接：按行读应答，读写都受当前步骤的截止时间约束。 */
class SmtpConnection {
  private socket: net.Socket;
  private buffer = '';
  private failure: Error | null = null;
  private wake: (() => void) | null = null;
  private until = 0;
  private readonly detachers: Array<() => void> = [];

  constructor(socket: net.Socket) {
    this.socket = socket;
    this.attach(socket);
  }

  /** 设定当前步骤的截止时间（毫秒时间戳）。 */
  setDeadline(until: number): void {
    this.until = until;
  }

  /** 关闭连接，正在等待的读写立即失败。 */
  destroy(reason: Error): void {
    this.fail(reason);
    this.socket.destroy();
  }

  private fail(error: Error): void {
    this.failure ??= error;
    this.notify();
  }

  private notify(): void {
    const wake = this.wake;
    this.wake = null;
    wake?.();
  }

  private attach(socket: net.Socket): void {
    const onData = (chunk: Buffer): void => {
      this.buffer += chunk.toString('latin1');
      if (this.buffer.length > MAX_REPLY_BUFFER) {
        this.destroy(new ProtocolError('reply too long'));
        return;
      }
      this.notify();
    };
    const onError = (error: Error): void => this.fail(error);
    const onClose = (): void => this.fail(new ClosedError('connection closed'));
    socket.on('data', onData);
    socket.on('error', onError);
    socket.on('end', onClose);
    socket.on('close', onClose);
    this.detachers.push(() => {
      socket.off('data', onData);
      socket.off('error', onError);
      socket.off('end', onClose);
      socket.off('close', onClose);
    });
  }

  /** 等到有新数据、连接出错或截止时间到。 */
  private waitForEvent(): Promise<void> {
    return new Promise((resolve, reject) => {
      const remaining = this.until - Date.now();
      if (remaining <= 0) {
        reject(new StepTimeoutError('step timeout'));
        return;
      }
      const timer = setTimeout(() => {
        this.wake = null;
        reject(new StepTimeoutError('step timeout'));
      }, remaining);
      this.wake = () => {
        clearTimeout(timer);
        resolve();
      };
    });
  }

  /** 等待某个条件成立（连接建立、TLS 握手完成）。 */
  async waitUntil(done: () => boolean): Promise<void> {
    for (;;) {
      if (done()) {
        return;
      }
      if (this.failure !== null) {
        throw this.failure;
      }
      await this.waitForEvent();
    }
  }

  /** 读一行（去掉行尾的 CRLF 或 LF）。 */
  async readLine(): Promise<string> {
    for (;;) {
      const end = this.buffer.indexOf('\n');
      if (end >= 0) {
        const line = this.buffer.slice(0, end);
        this.buffer = this.buffer.slice(end + 1);
        return line.endsWith('\r') ? line.slice(0, -1) : line;
      }
      if (this.failure !== null) {
        throw this.failure;
      }
      await this.waitForEvent();
    }
  }

  /** 读一条（可能多行的）应答（textproto ReadResponse）。 */
  async readReply(expect: number): Promise<Reply> {
    const first = parseCodeLine(await this.readLine());
    let { message, continued } = first;
    while (continued) {
      const line = await this.readLine();
      let next;
      try {
        next = parseCodeLine(line);
      } catch {
        next = null;
      }
      if (next === null || next.code !== first.code) {
        message += `\n${line.replace(/[\r\n]+$/, '')}`;
        continued = true;
        continue;
      }
      message += `\n${next.message}`;
      continued = next.continued;
    }
    if (!codeMatches(first.code, expect)) {
      throw new ReplyError(first.code);
    }
    return { code: first.code, message };
  }

  /** 写出数据，等它交给内核。 */
  async write(data: Buffer | string): Promise<void> {
    if (this.failure !== null) {
      throw this.failure;
    }
    const socket = this.socket;
    await new Promise<void>((resolve, reject) => {
      const remaining = this.until - Date.now();
      if (remaining <= 0) {
        reject(new StepTimeoutError('step timeout'));
        return;
      }
      const timer = setTimeout(() => reject(new StepTimeoutError('step timeout')), remaining);
      socket.write(data, (error) => {
        clearTimeout(timer);
        if (error) {
          reject(this.failure ?? error);
        } else {
          resolve();
        }
      });
    });
  }

  /** 等 TCP 连接建立（Dialer：按当前的截止时间）。 */
  async connected(): Promise<void> {
    let done = !this.socket.connecting;
    this.socket.once('connect', () => {
      done = true;
      this.notify();
    });
    await this.waitUntil(() => done);
  }

  /** 发一条命令并读应答（net/smtp Client#cmd）；命令含 CR、LF 时不发送（net/smtp validateLine）。 */
  async command(expect: number, line: string): Promise<Reply> {
    if (/[\r\n]/.test(line)) {
      throw new Error('SMTP 命令不能含 CR 或 LF');
    }
    await this.write(Buffer.from(`${line}\r\n`, 'utf8'));
    return this.readReply(expect);
  }

  /** 在当前连接上做 TLS 握手，之后的读写都经 TLS；握手前缓冲的明文丢弃（同 net/smtp）。 */
  async startTls(options: tls.ConnectionOptions): Promise<void> {
    for (const detach of this.detachers.splice(0)) {
      detach();
    }
    this.buffer = '';
    const secure = tls.connect({ ...options, socket: this.socket });
    this.socket = secure;
    this.attach(secure);
    let connected = false;
    secure.once('secureConnect', () => {
      connected = true;
      this.notify();
    });
    await this.waitUntil(() => connected);
  }
}

/** 认证的实现（net/smtp Auth）。 */
interface Authenticator {
  start(): { mechanism: string; initial: Buffer | null };
  next(challenge: Buffer, more: boolean): Buffer | null;
}

/** PLAIN：首个命令里带上凭据；服务端再回 334 时终止认证（PlainAuthenticator#doAuth 抛「PLAIN asked for more」）。 */
function plainAuth(username: string, password: string): Authenticator {
  return {
    start: () => ({ mechanism: 'PLAIN', initial: Buffer.from(`\u0000${username}\u0000${password}`, 'utf8') }),
    next: (_challenge, more) => {
      if (more) {
        throw new AuthError(PLAIN_CHALLENGE);
      }
      return null;
    },
  };
}

/** LOGIN：依次应答用户名、密码，再多的挑战按失败处理。 */
function loginAuth(username: string, password: string): Authenticator {
  let step = 0;
  return {
    start: () => {
      step = 0;
      return { mechanism: 'LOGIN', initial: null };
    },
    next: (_challenge, more) => {
      if (!more) {
        return null;
      }
      step++;
      if (step === 1) {
        return Buffer.from(username, 'utf8');
      }
      if (step === 2) {
        return Buffer.from(password, 'utf8');
      }
      throw new AuthError(LOGIN_EXTRA_REPLY);
    },
  };
}

/**
 * SMTPTransport#authenticate：按 LOGIN、PLAIN、DIGEST-MD5、NTLM 的顺序取第一个服务端支持的机制（XOAUTH2 默认关闭），这里
 * 只实现前两种。服务端支持某机制指 AUTH 扩展的参数里有它（不区分大小写）；LOGIN 另外兼容只写成 `AUTH=LOGIN` 的旧服务端，
 * 但前提是也声明了 AUTH 扩展（只声明 `AUTH=LOGIN` 时认证失败、不再投递，Go 侧实跑 output/go/mail-smtp-probe）。与 JavaMail
 * 一样，明文连接上也会认证。
 */
export function pickAuth(hasAuth: boolean, mechanisms: string, loginHack: boolean, username: string, password: string): Authenticator {
  if (!hasAuth) {
    throw new AuthError(NO_MECHANISM);
  }
  const offered = new Set(mechanisms.toUpperCase().split(/[ \t\r\n\v\f]+/).filter((item) => item !== ''));
  if (offered.has('LOGIN') || loginHack) {
    return loginAuth(username, password);
  }
  if (offered.has('PLAIN')) {
    return plainAuth(username, password);
  }
  throw new AuthError(NO_MECHANISM);
}

/**
 * EHLO 应答的扩展表：扩展名按 ASCII 转大写（同 JavaMail，服务端写成小写 `auth` 时照常认证；Go 的 net/smtp 按原样匹配，
 * 实跑 output/go/mail-smtp-probe 的 lower_auth），参数原样保留。
 */
function parseExtensions(message: string): Map<string, string> {
  const extensions = new Map<string, string>();
  const lines = message.split('\n');
  for (const line of lines.slice(1)) {
    const space = line.indexOf(' ');
    const name = space >= 0 ? line.slice(0, space) : line;
    extensions.set(name.replace(/[a-z]/g, (c) => c.toUpperCase()), space >= 0 ? line.slice(space + 1) : '');
  }
  return extensions;
}

/**
 * 按 Hutool MailUtil.send 的流程投递一封 HTML 邮件，返回 Message-ID。signal 触发时关闭连接，返回「发送已取消」。
 */
export async function sendMail(signal: AbortSignal | undefined, options: SmtpOptions, account: SmtpAccount, env: Envelope): Promise<string> {
  const stepMs = account.timeoutMillis > 0 ? account.timeoutMillis : DEFAULT_STEP_TIMEOUT_MS;
  const totalMs = MAX_SEND_DURATION_MS;
  const overallEnd = Date.now() + totalMs;
  let expired = false;
  let connection: SmtpConnection | null = null;
  const stop = (reason: Error): void => {
    connection?.destroy(reason);
  };
  const overallTimer = setTimeout(() => {
    expired = true;
    stop(new StepTimeoutError('overall timeout'));
  }, totalMs);
  const onAbort = (): void => stop(new ClosedError('canceled'));
  signal?.addEventListener('abort', onAbort, { once: true });
  const deadline = (): void => {
    connection?.setDeadline(Math.min(Date.now() + stepMs, overallEnd));
  };
  let dialing = true;
  const fail = (stage: string, error: unknown): SmtpSendError => {
    if (expired || Date.now() >= overallEnd) {
      return new SmtpSendError(stage, `超时（整体超过 ${totalMs} 毫秒）`);
    }
    if (signal?.aborted) {
      return new SmtpSendError(stage, '失败：发送已取消');
    }
    return classify(stage, stepMs, error, dialing);
  };
  const tlsOptions: tls.ConnectionOptions = {
    host: account.host,
    servername: net.isIP(account.host) === 0 ? account.host : undefined,
    ca: options.ca,
    minVersion: 'TLSv1.2',
  };
  try {
    if (signal?.aborted) {
      throw fail('连接', new ClosedError('canceled'));
    }
    let conn: SmtpConnection;
    try {
      // 端口不合法时 net.connect 同步抛出，按连接失败处理
      conn = new SmtpConnection(net.connect({ host: account.host, port: account.port }));
      connection = conn;
      deadline();
      await conn.connected();
    } catch (error) {
      throw fail('连接', error);
    }
    dialing = false;
    const name = localName(options);
    let extensions: Map<string, string> | null;
    try {
      deadline();
      if (account.ssl) {
        await conn.startTls(tlsOptions);
      }
      await conn.readReply(220);
      deadline();
      extensions = await hello(conn, name);
    } catch (error) {
      throw fail('连接', error);
    }
    const extension = (key: string): string | undefined => extensions?.get(key.toUpperCase());
    if (!account.ssl && account.startTls && extension('STARTTLS') !== undefined) {
      try {
        deadline();
        await conn.command(220, 'STARTTLS');
        await conn.startTls(tlsOptions);
        extensions = parseExtensions((await conn.command(250, `EHLO ${name}`)).message);
      } catch (error) {
        throw fail('STARTTLS ', error);
      }
    }
    const mechanisms = extension('AUTH');
    const loginHack = extension('AUTH=LOGIN') !== undefined;
    if (mechanisms !== undefined || loginHack) {
      try {
        const auth = pickAuth(mechanisms !== undefined, mechanisms ?? '', loginHack, account.username, account.password);
        deadline();
        await authenticate(conn, auth);
      } catch (error) {
        throw fail('认证', error);
      }
    }
    const messageId = newMessageId(name);
    try {
      const data = dotStuff(buildMessage(env, messageId));
      deadline();
      await conn.command(250, `MAIL FROM:<${env.from}>`);
      for (const list of [env.to, env.cc, env.bcc]) {
        for (const recipient of list) {
          deadline();
          await conn.command(25, `RCPT TO:<${recipient}>`);
        }
      }
      deadline();
      await conn.command(354, 'DATA');
      await conn.write(data);
      await conn.readReply(250);
    } catch (error) {
      throw fail('投递', error);
    }
    // 邮件已被接收：QUIT 只短暂等待，失败不影响结果
    conn.setDeadline(Math.min(Date.now() + Math.min(stepMs, QUIT_TIMEOUT_MS), overallEnd));
    try {
      await conn.command(221, 'QUIT');
    } catch {
      // 忽略
    }
    return messageId;
  } finally {
    clearTimeout(overallTimer);
    signal?.removeEventListener('abort', onAbort);
    stop(new ClosedError('finished'));
  }
}

/** EHLO，失败时改用 HELO（net/smtp Client#hello）；HELO 时没有扩展。 */
async function hello(conn: SmtpConnection, name: string): Promise<Map<string, string> | null> {
  try {
    return parseExtensions((await conn.command(250, `EHLO ${name}`)).message);
  } catch {
    await conn.command(250, `HELO ${name}`);
    return null;
  }
}

/** net/smtp Client#Auth：334 时解出挑战交给认证实现，235 结束；本地判定失败时发 `*` 取消本次认证。 */
async function authenticate(conn: SmtpConnection, auth: Authenticator): Promise<void> {
  const { mechanism, initial } = auth.start();
  const first = initial === null ? '' : initial.toString('base64');
  let reply = await conn.command(0, `AUTH ${mechanism} ${first}`.trim());
  for (;;) {
    let response: Buffer | null;
    try {
      if (reply.code === 334) {
        response = auth.next(decodeChallenge(reply.message), true);
      } else if (reply.code === 235) {
        response = auth.next(Buffer.from(reply.message, 'latin1'), false);
      } else {
        throw new ReplyError(reply.code);
      }
    } catch (error) {
      // 取消本次认证（不等应答），由调用方关闭连接
      await conn.write('*\r\n').catch(() => undefined);
      throw error;
    }
    if (response === null) {
      return;
    }
    reply = await conn.command(0, response.toString('base64'));
  }
}

/** 334 的挑战按标准 Base64 解码；不合法时按应答无法解析（Go 的 base64 解码失败同样终止认证）。 */
function decodeChallenge(message: string): Buffer {
  if (!/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(message)) {
    throw new ProtocolError('invalid base64 challenge');
  }
  return Buffer.from(message, 'base64');
}
