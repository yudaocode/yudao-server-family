/** 数据库存储器，对应 Java DBFileClient。 */
import type { EntityManager } from 'typeorm';

import { insertAudit } from '../../../framework/db/columns.js';
import type { ZoneClock } from '../../../framework/db/zone-clock.js';
import { SystemError } from '../../../framework/common/exception/service-exception.js';
import type { FileContentRepository } from '../file.repository.js';
import { type FileClient, formatFileUrl, PresignNotSupportedError } from './file-client.js';

/** DBFileClient：内容存 infra_file_content，同一路径可以有多行（不去重），读取取编号最大的一行。 */
export class DbFileClient implements FileClient {
  /** domain 为 null 表示配置已经换成别的存储器的类型。 */
  constructor(
    readonly id: bigint,
    private readonly domain: string | null,
    private readonly manager: EntityManager,
    private readonly contents: FileContentRepository,
    private readonly clock: ZoneClock,
  ) {}

  async upload(content: Buffer, path: string, _contentType: string, operator: bigint | null): Promise<string> {
    await this.contents.insert(this.manager, {
      config_id: this.id,
      path,
      content,
      ...insertAudit(this.clock.format(new Date()), operator),
    });
    if (this.domain === null) {
      throw new SystemError(`文件配置 ${this.id} 的配置类型不是数据库存储器，无法拼接访问地址`);
    }
    return formatFileUrl(this.domain, this.id, path);
  }

  async delete(path: string): Promise<void> {
    await this.contents.deleteByConfigIdAndPath(this.manager, this.id, path);
  }

  read(path: string): Promise<Buffer | null> {
    return this.contents.selectLatest(this.manager, this.id, path);
  }

  presignPut(): Promise<string> {
    return Promise.reject(new PresignNotSupportedError());
  }

  presignGet(): Promise<string> {
    return Promise.reject(new PresignNotSupportedError());
  }
}
