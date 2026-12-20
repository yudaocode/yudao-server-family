/** 数据库存储器，对应 Java DBFileClient。 */
import type { EntityManager } from 'typeorm';

import { insertAudit } from '../../../framework/db/columns.js';
import type { ZoneClock } from '../../../framework/db/zone-clock.js';
import type { FileContentRepository } from '../file.repository.js';
import { type FileClient, formatFileUrl, PresignNotSupportedError } from './file-client.js';

/** DBFileClient：内容存 infra_file_content，同一路径可以有多行（不去重），读取取编号最大的一行。 */
export class DbFileClient implements FileClient {
  constructor(
    readonly id: bigint,
    private readonly domain: string,
    private readonly manager: EntityManager,
    private readonly contents: FileContentRepository,
    private readonly clock: ZoneClock,
  ) {}

  /** 用另一个 EntityManager（事务）读写内容表：内容与文件记录在同一个库，一起提交或回滚。 */
  inTransaction(manager: EntityManager): DbFileClient {
    return new DbFileClient(this.id, this.domain, manager, this.contents, this.clock);
  }

  async upload(content: Buffer, path: string, _contentType: string, operator: bigint | null): Promise<string> {
    await this.contents.insert(this.manager, {
      config_id: this.id,
      path,
      content,
      ...insertAudit(this.clock.format(new Date()), operator),
    });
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
