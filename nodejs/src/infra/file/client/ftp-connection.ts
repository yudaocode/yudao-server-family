/**
 * 一条 FTP 控制连接（RFC 959 的最小子集：登录、TYPE、CWD、MKD、DELE、STOR、RETR、QUIT），供 FtpFileClient 使用。
 *
 * 不用第三方库：候选 basic-ftp 只有被动模式，Java（commons-net）的 `mode=Active` 要主动模式（PORT），且它的超时只有一个值，
 * Java 是连接 3 秒、每次读写 10 秒分开。控制连接按 UTF-8 收发（hutool Ftp 默认 `setControlEncoding("UTF-8")`）。
 *
 * - 被动模式：PASV 应答里的地址不用，数据连接连控制连接的对端地址（同 Go；commons-net 只在应答是内网地址时换成控制连接的
 *   主机，替身容器的 PASV 应答正是容器地址）；
 * - 主动模式：在控制连接的本地地址上监听随机端口，PORT（IPv6 为 EPRT）告诉服务器，传输命令发出后等服务器连进来。
 */
import { createConnection, createServer, isIPv4, type Server, type Socket } from 'node:net';

/** 服务器的应答码不是期望的值。 */
export class FtpReplyError extends Error {
  constructor(
    readonly code: number,
    readonly text: string,
  ) {
    super(`FTP 应答 ${code} ${text}`);
  }
}

interface Reply {
  code: number;
  text: string;
}

interface Waiter {
  resolve: (reply: Reply) => void;
  reject: (error: Error) => void;
  timer: NodeJS.Timeout;
}

/** 一次传输的数据连接：socket 在连接建立（被动）或服务器连进来（主动）后完成。 */
interface DataChannel {
  socket: Promise<Socket>;
  close(): void;
}

/** 在 timeoutMs 内建立 TCP 连接。 */
function dial(host: string, port: number, timeoutMs: number): Promise<Socket> {
  return new Promise((resolve, reject) => {
    const socket = createConnection({ host, port });
    const timer = setTimeout(() => {
      socket.destroy();
      reject(new Error(`连接 ${host}:${port} 超时`));
    }, timeoutMs);
    socket.once('connect', () => {
      clearTimeout(timer);
      socket.removeAllListeners('error');
      // 之后的错误由使用方各自监听；这里兜底，避免没有监听者时的 error 事件结束进程
      socket.on('error', () => undefined);
      resolve(socket);
    });
    socket.once('error', (error) => {
      clearTimeout(timer);
      reject(error);
    });
  });
}

export class FtpConnection {
  private buffer = Buffer.alloc(0);
  private multiCode: string | null = null;
  private multiLines: string[] = [];
  private readonly replies: Reply[] = [];
  private waiter: Waiter | null = null;
  private failure: Error | null = null;

  private constructor(
    private readonly socket: Socket,
    private readonly connectTimeoutMs: number,
    private readonly ioTimeoutMs: number,
  ) {
    socket.on('data', (chunk: Buffer) => this.onData(chunk));
    socket.on('error', (error) => this.fail(error));
    socket.on('close', () => this.fail(new Error('FTP 控制连接已关闭')));
  }

  /** 连接并读取欢迎应答（220）。 */
  static async connect(host: string, port: number, connectTimeoutMs: number, ioTimeoutMs: number): Promise<FtpConnection> {
    const socket = await dial(host, port, connectTimeoutMs);
    const connection = new FtpConnection(socket, connectTimeoutMs, ioTimeoutMs);
    try {
      FtpConnection.check(await connection.read(), [220]);
    } catch (error) {
      connection.destroy();
      throw error;
    }
    return connection;
  }

  private static check(reply: Reply, expected: readonly number[]): Reply {
    if (!expected.includes(reply.code)) {
      throw new FtpReplyError(reply.code, reply.text);
    }
    return reply;
  }

  private onData(chunk: Buffer): void {
    this.buffer = Buffer.concat([this.buffer, chunk]);
    for (let end = this.buffer.indexOf(0x0a); end >= 0; end = this.buffer.indexOf(0x0a)) {
      const line = this.buffer.subarray(0, end).toString('utf8').replace(/\r$/, '');
      this.buffer = this.buffer.subarray(end + 1);
      this.onLine(line);
    }
  }

  /** 单行应答 `123 文本`；多行应答以 `123-` 开头，到同一应答码加空格开头的一行结束。 */
  private onLine(line: string): void {
    if (this.multiCode !== null) {
      this.multiLines.push(line);
      if (line.startsWith(`${this.multiCode} `)) {
        this.push({ code: Number(this.multiCode), text: this.multiLines.join('\n') });
        this.multiCode = null;
      }
      return;
    }
    const match = /^(\d{3})([ -]?)(.*)$/.exec(line);
    if (match === null) {
      return;
    }
    if (match[2] === '-') {
      this.multiCode = match[1]!;
      this.multiLines = [match[3]!];
      return;
    }
    this.push({ code: Number(match[1]), text: match[3]! });
  }

  private push(reply: Reply): void {
    const waiter = this.waiter;
    if (waiter !== null) {
      this.waiter = null;
      clearTimeout(waiter.timer);
      waiter.resolve(reply);
      return;
    }
    this.replies.push(reply);
  }

  private fail(error: Error): void {
    this.failure ??= error;
    const waiter = this.waiter;
    if (waiter !== null) {
      this.waiter = null;
      clearTimeout(waiter.timer);
      waiter.reject(this.failure);
    }
  }

  /** 读下一条应答，10 秒（SO_TIMEOUT）没有收到时断开连接。 */
  private read(): Promise<Reply> {
    const queued = this.replies.shift();
    if (queued !== undefined) {
      return Promise.resolve(queued);
    }
    if (this.failure !== null) {
      return Promise.reject(this.failure);
    }
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.fail(new Error('FTP 读取应答超时'));
        this.socket.destroy();
      }, this.ioTimeoutMs);
      this.waiter = { resolve, reject, timer };
    });
  }

  private send(command: string): void {
    if (this.failure !== null) {
      throw this.failure;
    }
    this.socket.write(`${command}\r\n`, 'utf8');
  }

  /** 发出命令并要求应答码在 expected 里。 */
  async command(command: string, expected: readonly number[]): Promise<Reply> {
    this.send(command);
    return FtpConnection.check(await this.read(), expected);
  }

  /** USER、PASS（331 之后），登录后 TYPE I（二进制）。 */
  async login(username: string, password: string): Promise<void> {
    const reply = await this.command(`USER ${username}`, [230, 331]);
    if (reply.code === 331) {
      await this.command(`PASS ${password}`, [230, 202]);
    }
    await this.command('TYPE I', [200]);
  }

  /** 进入目录（250）。 */
  async cwd(dir: string): Promise<void> {
    await this.command(`CWD ${dir}`, [250]);
  }

  /** 建目录（257）。 */
  async mkd(dir: string): Promise<void> {
    await this.command(`MKD ${dir}`, [257]);
  }

  /** 删除文件（250）。 */
  async dele(name: string): Promise<void> {
    await this.command(`DELE ${name}`, [250]);
  }

  /** 被动模式（passive 为 true）或主动模式准备一次传输的数据连接。 */
  private async openData(passive: boolean): Promise<DataChannel> {
    if (passive) {
      const reply = await this.command('PASV', [227]);
      const match = /(\d+),(\d+),(\d+),(\d+),(\d+),(\d+)/.exec(reply.text);
      if (match === null) {
        throw new Error(`无法解析 PASV 应答：${reply.text}`);
      }
      const port = (Number(match[5]) & 255) * 256 + (Number(match[6]) & 255);
      const host = this.socket.remoteAddress;
      if (host === undefined) {
        throw new Error('FTP 控制连接已断开');
      }
      const socket = await dial(host, port, this.connectTimeoutMs);
      return { socket: Promise.resolve(socket), close: () => socket.destroy() };
    }
    const local = this.socket.localAddress;
    if (local === undefined) {
      throw new Error('FTP 控制连接已断开');
    }
    const server: Server = createServer();
    let accepted: Socket | null = null;
    const socket = new Promise<Socket>((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('FTP 主动模式等待数据连接超时')), this.ioTimeoutMs);
      server.once('connection', (incoming: Socket) => {
        clearTimeout(timer);
        incoming.on('error', () => undefined);
        accepted = incoming;
        server.close();
        resolve(incoming);
      });
      server.once('error', (error) => {
        clearTimeout(timer);
        reject(error);
      });
    });
    // 未被等待时的拒绝（例如传输命令被拒绝）不作为未处理的拒绝
    socket.catch(() => undefined);
    await new Promise<void>((resolve, reject) => {
      server.once('listening', resolve);
      server.once('error', reject);
      server.listen(0, local);
    });
    const port = (server.address() as { port: number }).port;
    if (isIPv4(local)) {
      await this.command(`PORT ${local.replaceAll('.', ',')},${port >> 8},${port & 255}`, [200]);
    } else {
      await this.command(`EPRT |2|${local}|${port}|`, [200]);
    }
    return {
      socket,
      close: () => {
        server.close();
        (accepted as Socket | null)?.destroy();
      },
    };
  }

  /** STOR：写入 name，同名覆盖。 */
  async store(name: string, content: Buffer, passive: boolean): Promise<void> {
    const data = await this.openData(passive);
    try {
      this.send(`STOR ${name}`);
      FtpConnection.check(await this.read(), [125, 150]);
      const socket = await data.socket;
      await new Promise<void>((resolve, reject) => {
        socket.setTimeout(this.ioTimeoutMs, () => socket.destroy(new Error('FTP 写入数据超时')));
        socket.once('error', reject);
        socket.once('close', () => resolve());
        socket.end(content);
      });
      FtpConnection.check(await this.read(), [226, 250]);
    } finally {
      data.close();
    }
  }

  /** RETR：读取 name 的全部内容。 */
  async retrieve(name: string, passive: boolean): Promise<Buffer> {
    const data = await this.openData(passive);
    try {
      this.send(`RETR ${name}`);
      FtpConnection.check(await this.read(), [125, 150]);
      const socket = await data.socket;
      const chunks: Buffer[] = [];
      await new Promise<void>((resolve, reject) => {
        socket.setTimeout(this.ioTimeoutMs, () => socket.destroy(new Error('FTP 读取数据超时')));
        socket.on('data', (chunk: Buffer) => chunks.push(chunk));
        socket.once('error', reject);
        socket.once('end', () => resolve());
      });
      FtpConnection.check(await this.read(), [226, 250]);
      return Buffer.concat(chunks);
    } finally {
      data.close();
    }
  }

  /** 发 QUIT 后断开，不等应答。 */
  close(): void {
    if (this.failure === null && !this.socket.destroyed) {
      this.socket.end('QUIT\r\n');
      setTimeout(() => this.socket.destroy(), 1_000).unref();
      return;
    }
    this.destroy();
  }

  destroy(): void {
    this.socket.destroy();
  }
}
