/**
 * 文件存储器的接口与公共部分（Java FileClient、AbstractFileClient）。DB（db-file-client.ts）、LOCAL（local-file-client.ts）、
 * FTP（ftp-file-client.ts）、SFTP（sftp-file-client.ts）、S3（s3-file-client.ts）五种，按配置构造见 file-client-factory.ts。
 */
import { SystemError } from '../../../framework/common/exception/service-exception.js';
import { getName } from '../file-path.js';
import { encodeUrlPath } from '../file-url.js';

/** FileClient 预签名的默认实现：DB、LOCAL、FTP、SFTP 抛 UnsupportedOperationException。 */
export class PresignNotSupportedError extends SystemError {
  constructor() {
    super('不支持的操作');
  }
}

/** FtpFileClient、SftpFileClient#CONNECTION_TIMEOUT：连接超时 3 秒。 */
export const REMOTE_CONNECT_TIMEOUT_MS = 3_000;
/** FtpFileClient、SftpFileClient#SO_TIMEOUT：每次读写等待的上限 10 秒。 */
export const REMOTE_IO_TIMEOUT_MS = 10_000;

/** AbstractFileClient#formatFileUrl：`{domain}/admin-api/infra/file/{配置编号}/get/{按段编码的 path}`。 */
export function formatFileUrl(domain: string, configId: bigint, path: string): string {
  return `${domain}/admin-api/infra/file/${configId}/get/${encodeUrlPath(path)}`;
}

/**
 * FtpFileClient、SftpFileClient#getFilePath：`basePath/path`；目录部分是去掉文件名后的前缀（`StrUtil.removeSuffix`，以 `/`
 * 结尾），文件名取最后一段。
 */
export function remotePath(basePath: string, path: string): { filePath: string; dir: string; name: string } {
  const filePath = `${basePath}/${path}`;
  const name = getName(filePath);
  return { filePath, dir: filePath.endsWith(name) ? filePath.slice(0, filePath.length - name.length) : filePath, name };
}

export interface FileClient {
  readonly id: bigint;
  /** 写入文件，返回访问 URL（FileClient#upload）。 */
  upload(content: Buffer, path: string, contentType: string, operator: bigint | null): Promise<string>;
  /** 删除文件（FileClient#delete）。 */
  delete(path: string): Promise<void>;
  /**
   * 读取文件内容（FileClient#getContent / getStream）。不存在时是否为 null 因存储器而异，照 Java：DB、LOCAL、FTP（550）
   * 为 null，S3、SFTP 抛异常（按系统异常）。
   */
  read(path: string): Promise<Buffer | null>;
  /** 预签名上传地址（FileClient#presignPutUrl），只有 S3 支持。 */
  presignPut(path: string): Promise<string>;
  /**
   * 预签名读取地址（FileClient#presignGetUrl），只有 S3 支持；url 可以是完整地址或对象名，expirationSeconds 为 null 时取默认
   * 24 小时。
   */
  presignGet(url: string, expirationSeconds?: number | null): Promise<string>;
}
