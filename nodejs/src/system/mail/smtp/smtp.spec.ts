/**
 * SMTP 投递与邮件头（移植 Go system/mail/smtp_test.go）：进程内的最小 SMTP 服务端按场景应答，核对命令、认证、TLS、失败原因
 * 与收到的邮件。TLS 用例的自签名证书由 openssl 命令行临时生成，没有 openssl 时跳过。
 */
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import tls from 'node:tls';

import { afterEach, describe, expect, it, vi } from 'vitest';

import { addressList, addressText, HEADER_LINE_LIMIT, subjectHeader } from './mail-header.js';
import {
  buildMessage,
  type Envelope,
  MAX_SEND_DURATION_MS,
  MESSAGE_ID_LIMIT,
  newMessageId,
  sendMail,
  type SmtpAccount,
  type SmtpOptions,
} from './smtp.js';

interface FakeConfig {
  implicit: boolean;
  ehlo: string[];
  reject: Map<string, string>;
  stall: string;
  /** 收到以此开头的命令后不再应答，也不关闭连接（不用计时器，适合假时钟）。 */
  hang: string;
  plainChallenge: boolean;
  credentials: { key: string; cert: string } | null;
}

/** 按行读写的服务端连接，可升级为 TLS。 */
class ServerLine {
  private buffer = '';
  private closed = false;
  private wake: (() => void) | null = null;

  constructor(private socket: net.Socket) {
    this.listen(socket);
  }

  private listen(socket: net.Socket): void {
    socket.on('data', (chunk: Buffer) => {
      this.buffer += chunk.toString('latin1');
      this.notify();
    });
    socket.on('close', () => {
      this.closed = true;
      this.notify();
    });
    socket.on('error', () => {
      this.closed = true;
      this.notify();
    });
  }

  private notify(): void {
    const wake = this.wake;
    this.wake = null;
    wake?.();
  }

  async readLine(): Promise<string | null> {
    for (;;) {
      const end = this.buffer.indexOf('\n');
      if (end >= 0) {
        const line = this.buffer.slice(0, end + 1);
        this.buffer = this.buffer.slice(end + 1);
        return line;
      }
      if (this.closed) {
        return null;
      }
      await new Promise<void>((resolve) => {
        this.wake = resolve;
      });
    }
  }

  write(line: string): void {
    if (!this.socket.destroyed) {
      this.socket.write(`${line}\r\n`);
    }
  }

  async upgrade(credentials: { key: string; cert: string }): Promise<boolean> {
    this.socket.removeAllListeners('data');
    this.socket.removeAllListeners('close');
    this.socket.removeAllListeners('error');
    this.buffer = '';
    const secure = new tls.TLSSocket(this.socket, { isServer: true, key: credentials.key, cert: credentials.cert });
    this.socket = secure;
    this.listen(secure);
    return new Promise((resolve) => {
      secure.once('secure', () => resolve(true));
      secure.once('error', () => resolve(false));
      secure.once('close', () => resolve(false));
    });
  }

  destroy(): void {
    this.socket.destroy();
  }
}

/** 进程内的最小 SMTP 服务端，按场景应答并记录收到的命令与邮件。 */
class FakeServer {
  readonly commands: string[] = [];
  data = '';
  authUser = '';
  authPass = '';
  tlsUsed = false;
  private readonly sockets = new Set<net.Socket>();
  private readonly timers = new Set<NodeJS.Timeout>();
  readonly server: net.Server;

  constructor(readonly config: FakeConfig) {
    this.server = net.createServer((socket) => {
      this.sockets.add(socket);
      socket.on('close', () => this.sockets.delete(socket));
      void this.handle(new ServerLine(socket));
    });
  }

  listen(): Promise<void> {
    return new Promise((resolve) => this.server.listen(0, '127.0.0.1', resolve));
  }

  get port(): number {
    return (this.server.address() as net.AddressInfo).port;
  }

  /** 服务端仍打开的连接数。 */
  get openSockets(): number {
    return this.sockets.size;
  }

  close(): void {
    for (const timer of this.timers) {
      clearTimeout(timer);
    }
    for (const socket of this.sockets) {
      socket.destroy();
    }
    this.server.close();
  }

  private async handle(conn: ServerLine): Promise<void> {
    const { config } = this;
    if (config.implicit) {
      if (config.credentials === null || !(await conn.upgrade(config.credentials))) {
        conn.destroy();
        return;
      }
      this.tlsUsed = true;
    }
    conn.write('220 fake ESMTP');
    for (;;) {
      const raw = await conn.readLine();
      if (raw === null) {
        return;
      }
      const line = raw.replace(/[\r\n]+$/, '');
      this.commands.push(line);
      const verb = (line.split(' ', 1)[0] ?? '').toUpperCase();
      if (config.stall !== '' && line.toUpperCase().startsWith(config.stall)) {
        const timer = setTimeout(() => conn.destroy(), 2000);
        this.timers.add(timer);
        return;
      }
      if (config.hang !== '' && line.toUpperCase().startsWith(config.hang)) {
        return;
      }
      const rejected = config.reject.get(verb);
      if (rejected !== undefined) {
        conn.write(rejected);
        continue;
      }
      switch (verb) {
        case 'EHLO': {
          const lines = ['fake', ...config.ehlo];
          lines.forEach((item, index) => conn.write(`250${index === lines.length - 1 ? ' ' : '-'}${item}`));
          break;
        }
        case 'HELO':
          conn.write('250 fake');
          break;
        case 'STARTTLS':
          conn.write('220 ready');
          if (config.credentials === null || !(await conn.upgrade(config.credentials))) {
            conn.destroy();
            return;
          }
          this.tlsUsed = true;
          config.ehlo = config.ehlo.filter((item) => item !== 'STARTTLS');
          break;
        case 'AUTH': {
          const fields = line.split(/\s+/);
          const mechanism = (fields[1] ?? '').toUpperCase();
          if (mechanism === 'PLAIN') {
            if (config.plainChallenge) {
              conn.write('334 bW9yZQ==');
              const reply = await conn.readLine();
              if (reply !== null) {
                this.commands.push(reply.replace(/[\r\n]+$/, ''));
              }
              conn.write('535 rejected');
              continue;
            }
            const parts = Buffer.from(fields[2] ?? '', 'base64').toString('utf8').split('\u0000');
            this.authUser = parts[1] ?? '';
            this.authPass = parts[2] ?? '';
          } else if (mechanism === 'LOGIN') {
            conn.write('334 VXNlcm5hbWU6');
            const user = (await conn.readLine()) ?? '';
            conn.write('334 UGFzc3dvcmQ6');
            const pass = (await conn.readLine()) ?? '';
            this.authUser = Buffer.from(user.trim(), 'base64').toString('utf8');
            this.authPass = Buffer.from(pass.trim(), 'base64').toString('utf8');
          }
          conn.write('235 ok');
          break;
        }
        case 'MAIL':
        case 'RCPT':
        case 'RSET':
        case 'NOOP':
          conn.write('250 ok');
          break;
        case 'DATA': {
          conn.write('354 go');
          let body = '';
          for (;;) {
            const next = await conn.readLine();
            if (next === null) {
              return;
            }
            if (next === '.\r\n') {
              break;
            }
            body += next;
          }
          this.data = Buffer.from(body, 'latin1').toString('utf8');
          conn.write('250 queued');
          break;
        }
        case 'QUIT':
          conn.write('221 bye');
          conn.destroy();
          return;
        default:
          conn.write('502 unknown');
      }
    }
  }
}

const servers: FakeServer[] = [];

afterEach(() => {
  // 假时钟用例失败或超时时 finally 不一定执行，这里兜底恢复
  vi.useRealTimers();
  for (const server of servers.splice(0)) {
    server.close();
  }
});

async function fakeServer(configure?: (config: FakeConfig) => void): Promise<FakeServer> {
  const config: FakeConfig = {
    implicit: false,
    ehlo: ['AUTH LOGIN PLAIN'],
    reject: new Map(),
    stall: '',
    hang: '',
    plainChallenge: false,
    credentials: null,
  };
  configure?.(config);
  const server = new FakeServer(config);
  await server.listen();
  servers.push(server);
  return server;
}

function testEnvelope(): Envelope {
  return {
    fromName: '芋道 测试',
    from: 'from@example.com',
    to: ['a@example.com', 'b@example.com'],
    cc: ['c@example.com'],
    bcc: ['secret@example.com'],
    subject: '标题 <b>&',
    html: `<p>你好，${'内容'.repeat(50)}</p>`,
    date: new Date(Date.UTC(2026, 11, 6, 10, 0, 0)),
  };
}

function account(port: number, overrides: Partial<SmtpAccount> = {}): SmtpAccount {
  return { host: '127.0.0.1', port, username: 'u', password: 'p', ssl: false, startTls: false, timeoutMillis: 2000, ...overrides };
}

async function errorOf(work: Promise<unknown>): Promise<string> {
  try {
    await work;
  } catch (error) {
    return (error as Error).message;
  }
  return 'ok';
}

/** 解码 RFC 2047 的 UTF-8 编码字（B、Q），相邻编码字之间的空白忽略。 */
function decodeWords(value: string): string {
  const joined = value.replace(/(\?=)\s+(=\?)/g, '$1$2');
  return joined.replace(/=\?UTF-8\?([BbQq])\?([^?]*)\?=/g, (_, kind: string, text: string) =>
    kind.toUpperCase() === 'B'
      ? Buffer.from(text, 'base64').toString('utf8')
      : Buffer.from(text.replace(/_/g, ' ').replace(/=([0-9A-F]{2})/gi, (__, hex: string) => String.fromCharCode(parseInt(hex, 16))), 'latin1').toString('utf8'),
  );
}

interface ParsedMessage {
  headers: Map<string, string>;
  body: string;
}

/** 拆出邮件头（展开折行）与正文。 */
function parseMessage(data: string): ParsedMessage {
  const split = data.indexOf('\r\n\r\n');
  const head = data.slice(0, split);
  const headers = new Map<string, string>();
  for (const line of head.replace(/\r\n(?=[ \t])/g, '').split('\r\n')) {
    const colon = line.indexOf(':');
    headers.set(line.slice(0, colon).toLowerCase(), line.slice(colon + 1).trim());
  }
  return { headers, body: data.slice(split + 4) };
}

describe('sendMail', () => {
  it('明文连接按 LOGIN 认证并投递，密送只进 RCPT', async () => {
    const server = await fakeServer();
    const id = await sendMail(undefined, { localName: 'test' }, account(server.port, { password: 'p@ss' }), testEnvelope());
    expect(id).toMatch(/^<[0-9a-f]{32}@test>$/);
    expect([server.authUser, server.authPass, server.tlsUsed]).toEqual(['u', 'p@ss', false]);
    expect(server.commands.filter((c) => c.startsWith('RCPT TO:'))).toEqual([
      'RCPT TO:<a@example.com>',
      'RCPT TO:<b@example.com>',
      'RCPT TO:<c@example.com>',
      'RCPT TO:<secret@example.com>',
    ]);
    expect(server.commands[0]).toBe('EHLO test');
    expect(server.commands).toContain('MAIL FROM:<from@example.com>');
    expect(server.commands.at(-1)).toBe('QUIT');
    const message = parseMessage(server.data);
    expect(decodeWords(message.headers.get('subject') ?? '')).toBe('标题 <b>&');
    expect(decodeWords(message.headers.get('from') ?? '')).toBe('芋道 测试 <from@example.com>');
    expect(message.headers.get('to')).toBe('a@example.com, b@example.com');
    expect(message.headers.get('cc')).toBe('c@example.com');
    expect(message.headers.has('bcc')).toBe(false);
    expect(message.headers.get('message-id')).toBe(id);
    expect(server.data).not.toContain('secret@');
    const date = message.headers.get('date') ?? '';
    expect(date).toMatch(/^(Mon|Tue|Wed|Thu|Fri|Sat|Sun), \d\d (Dec|Nov) 2026 \d\d:\d\d:00 [+-]\d{4}$/);
    expect(Date.parse(date)).toBe(testEnvelope().date.getTime());
    const boundary = /boundary="([^"]+)"/.exec(message.headers.get('content-type') ?? '')?.[1] ?? '';
    const part = message.body.split(`--${boundary}`)[1] ?? '';
    const partSplit = part.indexOf('\r\n\r\n');
    expect(part.slice(0, partSplit)).toContain('Content-Type: text/html; charset=UTF-8');
    expect(Buffer.from(part.slice(partSplit + 4).replace(/\r\n/g, ''), 'base64').toString('utf8')).toBe(testEnvelope().html);
  });

  it('按 Angus Mail 的顺序选择认证机制', async () => {
    const cases: Array<{ ehlo: string[]; want: string; err: string }> = [
      { ehlo: ['AUTH PLAIN'], want: 'AUTH PLAIN', err: '' },
      { ehlo: ['AUTH=LOGIN', 'AUTH CRAM-MD5 LOGIN'], want: 'AUTH LOGIN', err: '' },
      { ehlo: ['SIZE 100'], want: '', err: '' }, // 没有 AUTH 扩展：不认证
      { ehlo: ['AUTH CRAM-MD5'], want: '', err: 'SMTP 认证失败：服务器没有声明 LOGIN 或 PLAIN 认证' },
      // 同时声明 AUTH 时 AUTH=LOGIN 让 LOGIN 优先于 PLAIN；只声明 AUTH=LOGIN 时认证失败、不投递
      { ehlo: ['AUTH PLAIN', 'AUTH=LOGIN'], want: 'AUTH LOGIN', err: '' },
      { ehlo: ['AUTH=LOGIN'], want: '', err: 'SMTP 认证失败：服务器没有声明 LOGIN 或 PLAIN 认证' },
      // 扩展名不区分大小写（同 JavaMail；Go 的 net/smtp 视为没有声明）
      { ehlo: ['auth plain'], want: 'AUTH PLAIN', err: '' },
    ];
    for (const item of cases) {
      const server = await fakeServer((config) => {
        config.ehlo = item.ehlo;
      });
      const err = await errorOf(sendMail(undefined, {}, account(server.port), testEnvelope()));
      const auth = server.commands.filter((c) => c.startsWith('AUTH')).map((c) => c.split(/\s+/).slice(0, 2).join(' '));
      const mailed = server.commands.some((c) => c.startsWith('MAIL'));
      expect({ ehlo: item.ehlo, auth: auth.at(-1) ?? '', err, mailed }).toEqual({
        ehlo: item.ehlo,
        auth: item.want,
        err: item.err === '' ? 'ok' : item.err,
        mailed: item.err === '',
      });
    }
  });

  it('PLAIN 收到额外的 334 时终止认证、不投递', async () => {
    const server = await fakeServer((config) => {
      config.ehlo = ['AUTH PLAIN'];
      config.plainChallenge = true;
    });
    expect(await errorOf(sendMail(undefined, {}, account(server.port), testEnvelope()))).toBe('SMTP 认证失败：服务器对 PLAIN 认证要求继续应答');
    await new Promise((resolve) => setTimeout(resolve, 50));
    for (const command of server.commands) {
      expect(command.startsWith('MAIL') || command === '').toBe(false);
    }
  });

  it('取消时立即关闭连接；QUIT 不应答时按较短的时限收尾', async () => {
    const server = await fakeServer((config) => {
      config.stall = 'DATA';
    });
    const controller = new AbortController();
    // 服务端收到 DATA（客户端已在投递阶段等待）后再取消，不按固定延时，避免负载高时还停在认证阶段
    let start = 0;
    void vi.waitFor(() => expect(server.commands).toContain('DATA'), { timeout: 4000 }).then(() => {
      start = Date.now();
      controller.abort();
    });
    expect(await errorOf(sendMail(controller.signal, {}, account(server.port, { timeoutMillis: 5000 }), testEnvelope()))).toBe(
      'SMTP 投递失败：发送已取消',
    );
    expect(Date.now() - start).toBeLessThan(1000);
    const quit = await fakeServer((config) => {
      config.stall = 'QUIT';
    });
    start = Date.now();
    expect(await errorOf(sendMail(undefined, {}, account(quit.port, { timeoutMillis: 300 }), testEnvelope()))).toBe('ok');
    expect(Date.now() - start).toBeLessThan(1000);
  });

  it('库里账号的单步时限超过 10 分钟时，整次发送仍在 10 分钟到期并关闭连接（假时钟）', async () => {
    for (const timeoutMillis of [MAX_SEND_DURATION_MS + 100_000, 2_147_483_647]) {
      const server = await fakeServer((config) => {
        config.hang = 'DATA';
      });
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
      try {
        let settled = false;
        const work = errorOf(sendMail(undefined, {}, account(server.port, { timeoutMillis }), testEnvelope())).finally(() => {
          settled = true;
        });
        await vi.waitFor(() => expect(server.commands).toContain('DATA'), { timeout: 10_000 });
        await vi.advanceTimersByTimeAsync(MAX_SEND_DURATION_MS - 2_000);
        expect({ timeoutMillis, settled }).toEqual({ timeoutMillis, settled: false });
        await vi.advanceTimersByTimeAsync(2_000);
        await vi.waitFor(() => expect(settled).toBe(true), { timeout: 5_000 });
        expect(await work).toBe(`SMTP 投递超时（整体超过 ${MAX_SEND_DURATION_MS} 毫秒）`);
        await vi.waitFor(() => expect(server.openSockets).toBe(0), { timeout: 5_000 });
      } finally {
        vi.useRealTimers();
      }
    }
  }, 30_000);

  it('单步时限短于剩余总时限时仍按单步超时报告', async () => {
    const server = await fakeServer((config) => {
      config.hang = 'DATA';
    });
    expect(await errorOf(sendMail(undefined, {}, account(server.port, { timeoutMillis: 300 }), testEnvelope()))).toBe(
      'SMTP 投递超时（300 毫秒）',
    );
    await vi.waitFor(() => expect(server.openSockets).toBe(0), { timeout: 5_000 });
  });

  it('各阶段的失败归一成固定原因', async () => {
    const closed = net.createServer();
    await new Promise<void>((resolve) => closed.listen(0, '127.0.0.1', resolve));
    const closedPort = (closed.address() as net.AddressInfo).port;
    await new Promise<void>((resolve) => closed.close(() => resolve()));
    const cases: Array<{ name: string; configure?: (config: FakeConfig) => void; port?: number; want: string }> = [
      { name: '拒绝连接', port: closedPort, want: 'SMTP 连接失败：服务器拒绝连接' },
      { name: '认证被拒', configure: (c) => c.reject.set('AUTH', '535 bad credentials'), want: 'SMTP 认证失败：服务器永久拒绝，应答码 535' },
      { name: '收件人被拒', configure: (c) => c.reject.set('RCPT', '550 no such user'), want: 'SMTP 投递失败：服务器永久拒绝，应答码 550' },
      { name: '暂时拒绝', configure: (c) => c.reject.set('MAIL', '451 try later'), want: 'SMTP 投递失败：服务器暂时拒绝，应答码 451' },
      {
        name: '应答无法解析',
        configure: (c) => {
          c.reject.set('EHLO', 'hello');
          c.reject.set('HELO', 'hello');
        },
        want: 'SMTP 连接失败：服务器应答无法解析',
      },
      { name: 'DATA 超时', configure: (c) => (c.stall = 'DATA'), want: 'SMTP 投递超时（500 毫秒）' },
      { name: '端口不合法', port: 70000, want: 'SMTP 连接失败：无法连接服务器' },
      { name: '端口为负数', port: -2, want: 'SMTP 连接失败：无法连接服务器' },
    ];
    for (const item of cases) {
      const port = item.port ?? (await fakeServer(item.configure)).port;
      const err = await errorOf(sendMail(undefined, {}, account(port, { timeoutMillis: 500 }), testEnvelope()));
      expect({ name: item.name, err }).toEqual({ name: item.name, err: item.want });
    }
  });

  it('EHLO 失败时改用 HELO，HELO 没有扩展、不认证', async () => {
    const server = await fakeServer((config) => {
      config.reject.set('EHLO', '502 not implemented');
    });
    expect(await errorOf(sendMail(undefined, { localName: 'test' }, account(server.port), testEnvelope()))).toBe('ok');
    expect(server.commands.slice(0, 3)).toEqual(['EHLO test', 'HELO test', 'MAIL FROM:<from@example.com>']);
  });
});

describe('newMessageId', () => {
  it('本机名不合法或过长时用 localhost', () => {
    const cases: Array<[string, string]> = [
      ['mail-host.example', '@mail-host.example>'],
      ['', '@localhost>'],
      ['bad_host', '@localhost>'],
      ['主机', '@localhost>'],
      ['a'.repeat(220), `@${'a'.repeat(220)}>`],
      ['a'.repeat(221), '@localhost>'],
    ];
    for (const [host, suffix] of cases) {
      const id = newMessageId(host);
      expect(id.startsWith('<') && id.endsWith(suffix) && id.length <= MESSAGE_ID_LIMIT, host).toBe(true);
    }
  });
});

describe('邮件头折行（Hutool 6.0.0-M22 + Angus Mail 2.0.5 实跑的 DATA，见 Go smtp_test.go）', () => {
  it('收件人、抄送、发件人与 ASCII 主题逐字节一致', () => {
    const to = Array.from({ length: 6 }, (_, i) => `receiver-number-${i}@mail.example.org`);
    expect(addressList('To: '.length, to)).toBe(
      'receiver-number-0@mail.example.org, receiver-number-1@mail.example.org,\r\n' +
        '\treceiver-number-2@mail.example.org,\r\n\treceiver-number-3@mail.example.org,\r\n' +
        '\treceiver-number-4@mail.example.org,\r\n\treceiver-number-5@mail.example.org',
    );
    expect(addressList('Cc: '.length, ['cc-a@example.org', 'cc-receiver-with-long-name@sub.example.org'])).toBe(
      'cc-a@example.org, cc-receiver-with-long-name@sub.example.org',
    );
    expect(addressList('From: '.length, [addressText('芋道通知中心', 'sender@example.com')])).toBe(
      '=?UTF-8?B?6IqL6YGT6YCa55+l5Lit5b+D?= <sender@example.com>',
    );
    expect(subjectHeader('A very long plain ASCII subject line that goes on and on to exceed seventy six characters for folding')).toBe(
      'A very long plain ASCII subject line that goes on and on to exceed\r\n seventy six characters for folding',
    );
    expect(addressText('a "b", c', 'x@example.com')).toBe('"a \\"b\\", c" <x@example.com>');
  });

  it('中文长主题的每行不超过 76 个字符，解码后与原文相同', () => {
    const subject = '这是一封很长的中文主题，用来观察 MIME 编码后的折行方式，包含 ASCII words and 标点！还有更多的中文内容继续延长主题长度';
    const header = subjectHeader(subject);
    const lines = `Subject: ${header}`.split('\r\n');
    lines.forEach((line, index) => {
      expect(line.length <= HEADER_LINE_LIMIT && (index === 0 || line.startsWith(' ')), line).toBe(true);
    });
    expect(lines.length).toBeGreaterThanOrEqual(3);
    expect(decodeWords(header.replace(/\r\n/g, ''))).toBe(subject);
  });

  it('主题含换行时编码，不产生新的邮件头；没有发件人名称时只写地址', () => {
    const env = { ...testEnvelope(), subject: 'a\r\nBcc: evil@example.com', fromName: '' };
    const message = parseMessage(buildMessage(env, '<id@example.com>').toString('utf8'));
    expect(message.headers.has('bcc')).toBe(false);
    expect(message.headers.get('from')).toBe('from@example.com');
    expect(message.headers.get('subject')).toMatch(/^=\?UTF-8\?B\?/);
    expect(decodeWords(message.headers.get('subject') ?? '')).toBe('a\r\nBcc: evil@example.com');
  });

  it('正文按 76 列 Base64 输出，boundary 折到下一行', () => {
    const data = buildMessage(testEnvelope(), '<id@example.com>').toString('utf8');
    expect(data).toMatch(/\r\nContent-Type: multipart\/mixed; \r\n\tboundary="----=_Part_[0-9a-f]{24}"\r\n/);
    for (const line of data.split('\r\n')) {
      expect(line.length).toBeLessThanOrEqual(HEADER_LINE_LIMIT);
    }
  });
});

/** 为 127.0.0.1 与 localhost 签一张自签名证书（openssl 命令行）；没有 openssl 时为 null。 */
function selfSigned(): { key: string; cert: string } | null {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'yudao-smtp-'));
  try {
    execFileSync(
      'openssl',
      [
        'req',
        '-x509',
        '-newkey',
        'ec',
        '-pkeyopt',
        'ec_paramgen_curve:prime256v1',
        '-nodes',
        '-keyout',
        path.join(dir, 'key.pem'),
        '-out',
        path.join(dir, 'cert.pem'),
        '-days',
        '1',
        '-subj',
        '/CN=fake smtp',
        '-addext',
        'subjectAltName=DNS:localhost,IP:127.0.0.1',
      ],
      { stdio: 'ignore' },
    );
    return { key: readFileSync(path.join(dir, 'key.pem'), 'utf8'), cert: readFileSync(path.join(dir, 'cert.pem'), 'utf8') };
  } catch {
    return null;
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const credentials = selfSigned();

describe.skipIf(credentials === null)('STARTTLS 与隐式 TLS', () => {
  const pair = credentials as { key: string; cert: string };
  const options: SmtpOptions = { ca: pair.cert };

  it('开启 starttlsEnable 且服务端支持时升级后认证', async () => {
    const server = await fakeServer((config) => {
      config.credentials = pair;
      config.ehlo = ['STARTTLS', 'AUTH PLAIN'];
    });
    expect(await errorOf(sendMail(undefined, options, account(server.port, { startTls: true, timeoutMillis: 3000 }), testEnvelope()))).toBe('ok');
    expect([server.tlsUsed, server.authUser]).toEqual([true, 'u']);
  });

  it('没开 starttlsEnable 时服务端支持也不升级', async () => {
    const server = await fakeServer((config) => {
      config.credentials = pair;
      config.ehlo = ['STARTTLS', 'AUTH PLAIN'];
    });
    expect(await errorOf(sendMail(undefined, options, account(server.port, { timeoutMillis: 3000 }), testEnvelope()))).toBe('ok');
    expect(server.tlsUsed).toBe(false);
  });

  it('隐式 TLS；不信任的证书在连接阶段失败', async () => {
    const server = await fakeServer((config) => {
      config.credentials = pair;
      config.implicit = true;
    });
    expect(await errorOf(sendMail(undefined, options, account(server.port, { ssl: true, timeoutMillis: 3000 }), testEnvelope()))).toBe('ok');
    expect(server.tlsUsed).toBe(true);
    const untrusted = await fakeServer((config) => {
      config.credentials = pair;
      config.implicit = true;
    });
    expect(await errorOf(sendMail(undefined, {}, account(untrusted.port, { ssl: true, timeoutMillis: 3000 }), testEnvelope()))).toBe(
      'SMTP 连接失败：服务器证书校验失败',
    );
  });
});
