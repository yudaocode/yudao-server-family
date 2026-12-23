/** SFTP 存储器，对应 Java SftpFileClient（hutool Sftp + JSch），客户端库是 ssh2（纯 JS，不编译原生加速）。 */
import { Socket } from 'node:net';

import ssh2, { type ConnectConfig, type SFTPWrapper, type Stats } from 'ssh2';

import { SystemError } from '../../../framework/common/exception/service-exception.js';
import type { ClientConfig } from './client-config.js';
import {
  type FileClient,
  formatFileUrl,
  PresignNotSupportedError,
  REMOTE_CONNECT_TIMEOUT_MS,
  REMOTE_IO_TIMEOUT_MS,
  remotePath,
} from './file-client.js';

/** SFTP 状态码 SSH_FX_NO_SUCH_FILE。 */
const NO_SUCH_FILE = 2;

/** 一条已打开 SFTP 子系统的 SSH 连接。 */
interface Session {
  client: ssh2.Client;
  sftp: SFTPWrapper;
}

function failure(message: string, cause: unknown): SystemError {
  return new SystemError(message, { cause });
}

/** 把 SFTP 的回调方法包成 Promise，超过 10 秒（SO_TIMEOUT）没有完成时断开连接使它失败。 */
function run<T>(session: Session, operation: string, call: (done: (error: Error | null | undefined, value?: T) => void) => void): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(new Error(`SFTP ${operation}超时（${REMOTE_IO_TIMEOUT_MS / 1000} 秒）`));
      session.client.end();
    }, REMOTE_IO_TIMEOUT_MS);
    call((error, value) => {
      clearTimeout(timer);
      if (error) {
        reject(error);
        return;
      }
      resolve(value as T);
    });
  });
}

function statusCode(error: unknown): number | undefined {
  return (error as { code?: unknown } | null)?.code as number | undefined;
}

/**
 * SftpFileClient：文件写在 `basePath/path`，远程路径固定用 `/`。
 *
 * 每次操作新建一条 SSH 连接与 SFTP 子系统（连接、认证、操作、关闭），不复用（同 Go）。不校验服务器的主机密钥，与 Java 相同
 * （hutool JschUtil 把 StrictHostKeyChecking 设为 no）：中间人可以冒充服务器，记入 nodejs/AGENTS.md 第 13 节。
 */
export class SftpFileClient implements FileClient {
  constructor(
    readonly id: bigint,
    private readonly config: ClientConfig,
  ) {}

  /**
   * 连接并用密码认证（再试键盘交互，所有提问都回答密码，同 JSch 的 UserInfo）。连接与握手期间，对端连续 3 秒没有应答才算
   * 超时，不限总时长，同 JSch 的 connect(3000)。
   */
  private connect(): Promise<Session> {
    const password = this.config.str('password');
    const socket = new Socket();
    const options: ConnectConfig = {
      sock: socket,
      username: this.config.str('username'),
      password,
      tryKeyboard: true,
      readyTimeout: 0,
    };
    return new Promise<Session>((resolve, reject) => {
      const client = new ssh2.Client();
      let settled = false;
      const fail = (error: unknown) => {
        if (!settled) {
          settled = true;
          client.end();
          reject(failure('SSH 连接或认证失败', error));
        }
      };
      client.on('keyboard-interactive', (_name, _instructions, _lang, prompts, finish) => finish(prompts.map(() => password)));
      client.on('error', fail);
      client.on('close', () => fail(new Error('SSH 连接已关闭')));
      socket.setTimeout(REMOTE_CONNECT_TIMEOUT_MS, () => {
        fail(new Error(`连接或握手超过 ${REMOTE_CONNECT_TIMEOUT_MS / 1000} 秒没有应答`));
        socket.destroy();
      });
      client.on('ready', () => {
        socket.setTimeout(0);
        const timer = setTimeout(() => fail(new Error('初始化 SFTP 子系统超时')), REMOTE_IO_TIMEOUT_MS);
        client.sftp((error, sftp) => {
          clearTimeout(timer);
          if (error) {
            fail(error);
            return;
          }
          settled = true;
          resolve({ client, sftp });
        });
      });
      try {
        socket.connect(this.config.int('port') ?? 0, this.config.str('host'));
        client.connect(options);
      } catch (error) {
        fail(error);
      }
    });
  }

  private async withSession<T>(action: (session: Session) => Promise<T>): Promise<T> {
    const session = await this.connect();
    try {
      return await action(session);
    } finally {
      session.client.end();
    }
  }

  /** SftpFileClient#upload：先逐级创建父目录，再写入，同名文件截断后覆盖（JSch 的 OVERWRITE 模式）。 */
  async upload(content: Buffer, path: string): Promise<string> {
    const { filePath, dir } = remotePath(this.config.str('basePath'), path);
    await this.withSession(async (session) => {
      try {
        await mkdirs(session, dir);
      } catch (error) {
        throw failure(`创建目录 (${dir}) 失败`, error);
      }
      try {
        await run<void>(session, '写入', (done) => session.sftp.writeFile(filePath, content, (error) => done(error)));
      } catch (error) {
        throw failure(`上传文件到目标目录 (${filePath}) 失败`, error);
      }
    });
    return formatFileUrl(this.config.str('domain'), this.id, path);
  }

  /** SftpFileClient#delete（hutool Sftp#delFile 即 ChannelSftp#rm）：文件不存在或是目录时 Java 抛异常，这里同样按系统异常。 */
  async delete(path: string): Promise<void> {
    const { filePath } = remotePath(this.config.str('basePath'), path);
    await this.withSession(async (session) => {
      try {
        const stats = await run<Stats>(session, '查询文件', (done) => session.sftp.stat(filePath, done));
        if (stats.isDirectory()) {
          throw new Error('是目录');
        }
        await run<void>(session, '删除文件', (done) => session.sftp.unlink(filePath, (error) => done(error)));
      } catch (error) {
        throw failure(`删除文件 (${filePath}) 失败`, error);
      }
    });
  }

  /**
   * SftpFileClient#getStream：文件不存在时 JSch 的 `get` 抛 SftpException（Java 包成 JschRuntimeException，不返回 null），这里
   * 同样按系统异常，下载接口不是 404。
   */
  async read(path: string): Promise<Buffer> {
    const { filePath } = remotePath(this.config.str('basePath'), path);
    return this.withSession(async (session) => {
      try {
        const stats = await run<Stats>(session, '查询文件', (done) => session.sftp.stat(filePath, done));
        if (stats.isDirectory()) {
          throw new Error('是目录');
        }
        return await run<Buffer>(session, '读取', (done) => session.sftp.readFile(filePath, done));
      } catch (error) {
        throw failure(`读取文件 (${filePath}) 失败`, error);
      }
    });
  }

  presignPut(): Promise<string> {
    return Promise.reject(new PresignNotSupportedError());
  }

  presignGet(): Promise<string> {
    return Promise.reject(new PresignNotSupportedError());
  }
}

/**
 * hutool Sftp#mkDirs：从根（绝对路径）或当前目录起逐级确认目录存在，不存在时创建；创建失败（例如并发上传已经建好）不单独
 * 报错，以随后能否确认是目录为准。
 */
async function mkdirs(session: Session, dir: string): Promise<void> {
  const parts = dir.split('/');
  let current = dir.startsWith('/') ? '' : '.';
  for (const part of parts) {
    if (part === '') {
      continue;
    }
    current = `${current}/${part}`;
    const target = current;
    try {
      const stats = await run<Stats>(session, '查询目录', (done) => session.sftp.stat(target, done));
      if (stats.isDirectory()) {
        continue;
      }
    } catch (error) {
      if (statusCode(error) !== NO_SUCH_FILE) {
        throw error;
      }
    }
    try {
      await run<void>(session, '创建目录', (done) => session.sftp.mkdir(target, (error) => done(error)));
    } catch {
      // 以随后的确认为准
    }
    const stats = await run<Stats>(session, '查询目录', (done) => session.sftp.stat(target, done));
    if (!stats.isDirectory()) {
      throw new Error(`${target} 不是目录`);
    }
  }
}
