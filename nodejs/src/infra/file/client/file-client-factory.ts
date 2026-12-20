/** 按存储器配置构造客户端，对应 Java FileClientFactoryImpl。 */
import type { EntityManager } from 'typeorm';

import type { ZoneClock } from '../../../framework/db/zone-clock.js';
import { FileStorage } from '../../enums/index.js';
import type { FileContentRepository } from '../file.repository.js';
import { type ClientConfig, UnknownStorageError } from './client-config.js';
import type { FileClient } from './file-client.js';
import { DbFileClient } from './db-file-client.js';
import { FtpFileClient } from './ftp-file-client.js';
import { LocalFileClient } from './local-file-client.js';
import { S3FileClient } from './s3-file-client.js';
import { SftpFileClient } from './sftp-file-client.js';

/** 按配置构造客户端；构造不访问网络，配置不合法（FTP 的连接模式、S3 的 endpoint）时按系统异常。 */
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
      return new FtpFileClient(configId, config);
    case FileStorage.SFTP:
      return new SftpFileClient(configId, config);
    case FileStorage.S3:
      return new S3FileClient(configId, config);
    default:
      throw new UnknownStorageError();
  }
}
