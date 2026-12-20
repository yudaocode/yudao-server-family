import { createConnection, createServer, type Server, type Socket } from 'node:net';

import { afterEach, describe, expect, it } from 'vitest';

import { FtpConnection, FtpReplyError } from './ftp-connection.js';

/**
 * 协议层回归：本进程里的最小 FTP 对端（只认本客户端会发的命令），核对主动模式（PORT，服务器连回客户端）与被动模式
 * （PASV，客户端连服务器）的数据连接与应答码处理。E2E 的 FTP 替身在容器里，宿主上的服务用主动模式时 vsftpd 拒绝
 * 127.0.0.1 的 PORT（500 Illegal PORT command），这里补上主动模式在可达网络里的行为。
 */
class FakeFtpServer {
  readonly files = new Map<string, Buffer>();
  readonly commands: string[] = [];
  private readonly server: Server;

  constructor() {
    this.server = createServer((control) => this.session(control));
  }

  async listen(): Promise<number> {
    await new Promise<void>((resolve) => this.server.listen(0, '127.0.0.1', resolve));
    return (this.server.address() as { port: number }).port;
  }

  close(): Promise<void> {
    return new Promise((resolve) => this.server.close(() => resolve()));
  }

  private session(control: Socket): void {
    let pending = '';
    let dataTarget: { host: string; port: number } | null = null;
    // 被动模式：客户端在发出传输命令之前就连进来，PASV 时即接住第一条连接
    let passive: Promise<Socket> | null = null;
    const reply = (line: string) => control.write(`${line}\r\n`);
    const openData = async (): Promise<Socket> => {
      if (passive !== null) {
        const accepted = passive;
        passive = null;
        return accepted;
      }
      const target = dataTarget!;
      return new Promise((resolve, reject) => {
        const socket = createConnection(target.port, target.host, () => resolve(socket));
        socket.once('error', reject);
      });
    };
    const handle = async (line: string) => {
      this.commands.push(line);
      const [verb = '', ...rest] = line.split(' ');
      const arg = rest.join(' ');
      switch (verb) {
        case 'USER':
          reply('331 Please specify the password.');
          return;
        case 'PASS':
          reply(arg === 'secret' ? '230 Login successful.' : '530 Login incorrect.');
          return;
        case 'TYPE':
          reply('200 Switching to Binary mode.');
          return;
        case 'PORT': {
          const parts = arg.split(',').map(Number);
          dataTarget = { host: parts.slice(0, 4).join('.'), port: parts[4]! * 256 + parts[5]! };
          reply('200 PORT command successful.');
          return;
        }
        case 'PASV': {
          const listener = createServer();
          passive = new Promise((resolve) =>
            listener.once('connection', (socket: Socket) => {
              listener.close();
              resolve(socket);
            }),
          );
          await new Promise<void>((resolve) => listener.listen(0, '127.0.0.1', resolve));
          const port = (listener.address() as { port: number }).port;
          // 应答里故意写一个不可达的地址：客户端应连控制连接的对端
          reply(`227 Entering Passive Mode (10,255,255,1,${port >> 8},${port & 255}).`);
          return;
        }
        case 'STOR': {
          reply('150 Ok to send data.');
          const socket = await openData();
          const chunks: Buffer[] = [];
          socket.on('data', (chunk: Buffer) => chunks.push(chunk));
          socket.once('end', () => {
            this.files.set(arg, Buffer.concat(chunks));
            reply('226 Transfer complete.');
          });
          return;
        }
        case 'RETR': {
          const content = this.files.get(arg);
          if (content === undefined) {
            reply('550 Failed to open file.');
            return;
          }
          reply('150 Opening BINARY mode data connection.');
          const socket = await openData();
          socket.end(content, () => reply('226 Transfer complete.'));
          return;
        }
        case 'QUIT':
          reply('221 Goodbye.');
          control.end();
          return;
        default:
          reply('502 Command not implemented.');
      }
    };
    control.on('error', () => undefined);
    control.on('data', (chunk: Buffer) => {
      pending += chunk.toString('utf8');
      for (let end = pending.indexOf('\r\n'); end >= 0; end = pending.indexOf('\r\n')) {
        const line = pending.slice(0, end);
        pending = pending.slice(end + 2);
        void handle(line);
      }
    });
    // 多行欢迎应答
    control.write('220-Welcome\r\n220 FTP ready\r\n');
  }
}

describe('FtpConnection', () => {
  let server: FakeFtpServer | null = null;

  afterEach(async () => {
    await server?.close();
    server = null;
  });

  for (const passive of [false, true]) {
    it(`${passive ? '被动' : '主动'}模式写入后读回同样的字节`, async () => {
      server = new FakeFtpServer();
      const port = await server.listen();
      const connection = await FtpConnection.connect('127.0.0.1', port, 3_000, 10_000);
      try {
        await connection.login('ftpuser', 'secret');
        const content = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x00, 0xff, 0x0d, 0x0a]);
        await connection.store('a.png', content, passive);
        expect(server.files.get('a.png')).toEqual(content);
        expect(await connection.retrieve('a.png', passive)).toEqual(content);
        const verbs = server.commands.map((line) => line.split(' ')[0]);
        expect(verbs.filter((verb) => verb === (passive ? 'PASV' : 'PORT'))).toHaveLength(2);
        if (!passive) {
          expect(server.commands.find((line) => line.startsWith('PORT '))).toMatch(/^PORT 127,0,0,1,\d+,\d+$/);
        }
      } finally {
        connection.close();
      }
    });
  }

  it('应答码不符时抛 FtpReplyError（登录失败 530、文件不存在 550）', async () => {
    server = new FakeFtpServer();
    const port = await server.listen();
    const connection = await FtpConnection.connect('127.0.0.1', port, 3_000, 10_000);
    try {
      await expect(connection.login('ftpuser', 'wrong')).rejects.toMatchObject({ code: 530 });
      const other = await FtpConnection.connect('127.0.0.1', port, 3_000, 10_000);
      try {
        await other.login('ftpuser', 'secret');
        const error = await other.retrieve('missing.png', false).catch((cause: unknown) => cause);
        expect(error).toBeInstanceOf(FtpReplyError);
        expect((error as FtpReplyError).code).toBe(550);
      } finally {
        other.close();
      }
    } finally {
      connection.close();
    }
  });
});
