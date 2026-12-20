/**
 * 文件存储器的接口与公共部分（Java FileClient、AbstractFileClient）。本阶段实现 DB（db-file-client.ts）与 LOCAL
 * （local-file-client.ts）两种，按配置构造见 file-client-factory.ts；FTP、SFTP、S3 的配置可以保存、查询，构造客户端时按系统异常
 * 返回（nodejs/AGENTS.md 第 13 节）。
 */
import { SystemError } from '../../../framework/common/exception/service-exception.js';
import { encodeUrlPath } from '../file-url.js';

/** FileClient 预签名的默认实现：DB、LOCAL、FTP、SFTP 抛 UnsupportedOperationException。 */
export class PresignNotSupportedError extends SystemError {
  constructor() {
    super('不支持的操作');
  }
}

/** AbstractFileClient#formatFileUrl：`{domain}/admin-api/infra/file/{配置编号}/get/{按段编码的 path}`。 */
export function formatFileUrl(domain: string, configId: bigint, path: string): string {
  return `${domain}/admin-api/infra/file/${configId}/get/${encodeUrlPath(path)}`;
}

export interface FileClient {
  readonly id: bigint;
  /** 写入文件，返回访问 URL（FileClient#upload）。 */
  upload(content: Buffer, path: string, contentType: string, operator: bigint | null): Promise<string>;
  /** 删除文件（FileClient#delete）。 */
  delete(path: string): Promise<void>;
  /** 读取文件内容，不存在时为 null（FileClient#getContent / getStream）。 */
  read(path: string): Promise<Buffer | null>;
  /** 预签名上传地址（FileClient#presignPutUrl）。 */
  presignPut(path: string): Promise<string>;
  /** 预签名读取地址（FileClient#presignGetUrl）。 */
  presignGet(url: string): Promise<string>;
}
