/** FTP 存储器，对应 Java FtpFileClient（hutool Ftp + commons-net）。 */
import { SystemError } from '../../../framework/common/exception/service-exception.js';
import type { ClientConfig } from './client-config.js';
import { FtpConnection, FtpReplyError } from './ftp-connection.js';
import {
  type FileClient,
  formatFileUrl,
  PresignNotSupportedError,
  REMOTE_CONNECT_TIMEOUT_MS,
  REMOTE_IO_TIMEOUT_MS,
  remotePath,
} from './file-client.js';

/** FTPReply.FILE_UNAVAILABLE：文件或目录不存在、不可用。 */
const FILE_UNAVAILABLE = 550;

/** 操作失败（连接、登录、读写），按系统异常；cause 是原始错误。 */
function failure(message: string, cause: unknown): SystemError {
  return new SystemError(message, { cause });
}

/** 模拟 Java `StrUtil.trim(dir).split("[\\\\/]+")`：没有分隔符时原样一段；结尾的空串去掉，开头的空串（绝对路径）保留。 */
export function splitDirs(dir: string): string[] {
  const parts = dir.trim().split(/[\\/]+/);
  if (parts.length === 1) {
    return parts;
  }
  while (parts.length > 0 && parts[parts.length - 1] === '') {
    parts.pop();
  }
  return parts;
}

/**
 * FtpFileClient：文件写在 `basePath/path`。
 *
 * 每次操作新建一条连接（连接、登录、操作、QUIT），不复用：FTP 的控制连接一次只能处理一条命令，不是并发安全的；Java 的共享
 * 连接要靠 synchronized 与 reconnectIfTimeout。每次新建既并发安全又没有失效连接要处理，代价是每次多一次 TCP 与登录往返
 * （同 Go）。
 */
export class FtpFileClient implements FileClient {
  private readonly passive: boolean;

  /** FtpFileClient#doInit：连接模式按 hutool FtpMode.valueOf 精确匹配 Active、Passive，其它值报错（按系统异常）。 */
  constructor(
    readonly id: bigint,
    private readonly config: ClientConfig,
  ) {
    const mode = config.str('mode');
    if (mode !== 'Active' && mode !== 'Passive') {
      throw new SystemError(`No enum constant cn.hutool.extra.ftp.FtpMode.${mode}`);
    }
    this.passive = mode === 'Passive';
  }

  /** 连接并登录：连接 3 秒，每次读写 10 秒。 */
  private async connect(): Promise<FtpConnection> {
    let connection: FtpConnection;
    try {
      connection = await FtpConnection.connect(this.config.str('host'), this.config.int('port') ?? 0, REMOTE_CONNECT_TIMEOUT_MS, REMOTE_IO_TIMEOUT_MS);
    } catch (error) {
      throw failure('连接 FTP 服务器失败', error);
    }
    try {
      await connection.login(this.config.str('username'), this.config.str('password'));
    } catch (error) {
      connection.destroy();
      throw failure('登录 FTP 服务器失败', error);
    }
    return connection;
  }

  private async withConnection<T>(action: (connection: FtpConnection) => Promise<T>): Promise<T> {
    const connection = await this.connect();
    try {
      return await action(connection);
    } finally {
      connection.close();
    }
  }

  /** FtpFileClient#upload：逐级进入目录（不存在则创建），再按文件名写入，同名文件覆盖。 */
  async upload(content: Buffer, path: string): Promise<string> {
    const { filePath, dir, name } = remotePath(this.config.str('basePath'), path);
    await this.withConnection(async (connection) => {
      try {
        await mkdirs(connection, dir);
        await connection.store(name, content, this.passive);
      } catch (error) {
        throw failure(`上传文件到目标目录 (${filePath}) 失败`, error);
      }
    });
    return formatFileUrl(this.config.str('domain'), this.id, path);
  }

  /**
   * FtpFileClient#delete（hutool Ftp#delFile）：进入文件所在目录，进不去时报错；DELE 被服务器拒绝（含文件不存在）时 hutool
   * 只返回 false、不抛异常，所以不报错，只有连接类错误才抛出。
   */
  async delete(path: string): Promise<void> {
    const { filePath, dir, name } = remotePath(this.config.str('basePath'), path);
    await this.withConnection(async (connection) => {
      try {
        await connection.cwd(dir);
      } catch (error) {
        throw failure(`Can not change dir [${dir}] to delete file [${filePath}]`, error);
      }
      try {
        await connection.dele(name);
      } catch (error) {
        if (!(error instanceof FtpReplyError)) {
          throw failure(`删除文件 (${filePath}) 失败`, error);
        }
      }
    });
  }

  /** FtpFileClient#getStream：目录或文件不存在（应答码 550）为 null，下载接口按 404；其它失败按系统异常。 */
  async read(path: string): Promise<Buffer | null> {
    const { filePath, dir, name } = remotePath(this.config.str('basePath'), path);
    return this.withConnection(async (connection) => {
      try {
        await connection.cwd(dir);
        return await connection.retrieve(name, this.passive);
      } catch (error) {
        if (error instanceof FtpReplyError && error.code === FILE_UNAVAILABLE) {
          return null;
        }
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
 * hutool Ftp#mkDirs + cd：绝对路径先进入根目录，逐级进入，进不去就创建后再进入；创建失败（例如并发上传已经建好）不单独
 * 报错，以随后能否进入为准。结束时当前目录就是 dir。
 */
async function mkdirs(connection: FtpConnection, dir: string): Promise<void> {
  const parts = splitDirs(dir);
  if (parts.length > 0 && parts[0] === '') {
    await connection.cwd('/');
  }
  for (const part of parts) {
    if (part === '') {
      continue;
    }
    try {
      await connection.cwd(part);
      continue;
    } catch (error) {
      if (!(error instanceof FtpReplyError)) {
        throw error;
      }
    }
    try {
      await connection.mkd(part);
    } catch (error) {
      if (!(error instanceof FtpReplyError)) {
        throw error;
      }
    }
    await connection.cwd(part);
  }
}
