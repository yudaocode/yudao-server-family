/** 按存储器配置构造客户端，对应 Java FileClientFactoryImpl。 */
import type { EntityManager } from 'typeorm';

import type { ZoneClock } from '../../../framework/db/zone-clock.js';
import { SystemError } from '../../../framework/common/exception/service-exception.js';
import { FileStorage } from '../../enums/index.js';
import type { FileContentRepository } from '../file.repository.js';
import { type ClientConfig, UnknownStorageError } from './client-config.js';
import type { FileClient } from './file-client.js';
import { DbFileClient } from './db-file-client.js';
import { LocalFileClient } from './local-file-client.js';

/** 按配置构造客户端；FTP、SFTP、S3 本阶段未实现，按系统异常返回。 */
export function newFileClient(
  configId: bigint,
  config: ClientConfig,
  manager: EntityManager,
  contents: FileContentRepository,
  clock: ZoneClock,
): FileClient {
  switch (config.storage) {
    case FileStorage.DB:
      return new DbFileClient(configId, config.str('domain'), manager, contents, clock);
    case FileStorage.LOCAL:
      return new LocalFileClient(configId, config.str('basePath'), config.str('domain'));
    case FileStorage.FTP:
    case FileStorage.SFTP:
    case FileStorage.S3:
      throw new SystemError(`文件存储器 ${config.storage} 尚未实现`);
    default:
      throw new UnknownStorageError();
  }
}
