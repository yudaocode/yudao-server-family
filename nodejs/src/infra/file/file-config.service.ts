/**
 * 文件配置（FileConfigServiceImpl）。
 *
 * Java 用 Guava 本地缓存（10 秒刷新）保存各配置的客户端；这里每次读库里的配置，没有多实例下最长 10 秒的延迟。配置删除后
 * 沿用本进程用过的客户端（同 Java，nodejs/AGENTS.md 第 13 节）。
 */
import { randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import { readCommittedTransaction } from '../../framework/db/database.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import { isJavaWhitespace } from '../../framework/common/util/string/string.js';
import type { JavaValue } from '../../framework/common/util/json/json-value.js';
import { ErrorCodes } from '../enums/error-code.js';
import { FileStorage } from '../enums/index.js';
import { type ClientConfig, parseClientConfig, parseStoredConfig } from './client/client-config.js';
import { DbFileClient } from './client/db-file-client.js';
import { type FileClient } from './client/file-client.js';
import { newFileClient } from './client/file-client-factory.js';
import type { FileConfigSaveReqVO } from './file.dto.js';
import { type FileConfigPageQuery, FileConfigRepository, type FileConfigRow, FileContentRepository } from './file.repository.js';

/** testFileConfig 上传的测试图片，取自 Java yudao-module-infra/src/main/resources/file/erweima.jpg（9be291b8，MIT）。 */
const TEST_IMAGE_URL = new URL('../../../resources/file/erweima.jpg', import.meta.url);
let testImage: Buffer | null = null;

function loadTestImage(): Buffer {
  testImage ??= readFileSync(fileURLToPath(TEST_IMAGE_URL));
  return testImage;
}

/** 文件配置行与解析好的存储配置；库里的 config 是空白时为 null。 */
export interface FileConfigWithClient {
  row: FileConfigRow;
  config: ClientConfig | null;
}

/** 本进程用过的客户端：第一次构造时的存储器，与最近一次用到的配置。 */
interface UsedClient {
  readonly storage: number;
  config: ClientConfig;
}

/**
 * 解析库里的 config：Java 读出每一行时由 FileClientConfigTypeHandler 解析，失败时整个查询按系统异常。MyBatis-Plus
 * AbstractJsonTypeHandler 先判断 `StringUtils.isBlank(json)`（逐字符 Character#isWhitespace，不换行空格不算），空白时为 null、
 * 不解析。
 */
function parsedOf(row: FileConfigRow): FileConfigWithClient {
  if ([...row.config].every((ch) => isJavaWhitespace(ch.codePointAt(0)!))) {
    return { row, config: null };
  }
  try {
    return { row, config: parseStoredConfig(row.config) };
  } catch (error) {
    throw new SystemError(`文件配置 ${row.id} 的存储配置无法解析`, { cause: error });
  }
}

@Injectable()
export class FileConfigService {
  /** FileClientFactoryImpl#clients：按配置编号保存，只增不删，进程重启后清空。 */
  private readonly usedClients = new Map<bigint, UsedClient>();

  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(FileConfigRepository) private readonly repository: FileConfigRepository,
    @Inject(FileContentRepository) private readonly contents: FileContentRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  private audit(operator: bigint | null): Record<string, string | null> {
    return updateAudit(this.clock.format(new Date()), operator);
  }

  /**
   * FileConfigServiceImpl#createFileConfig：config 按 storage 的配置类解析并校验，新建的不是主配置。请求里带 id 时照写
   * （主键冲突按系统异常），不带或为 0 时自增。
   */
  async createFileConfig(operator: bigint | null, req: FileConfigSaveReqVO, raw: JavaValue): Promise<bigint> {
    const config = parseClientConfig(req.storage!, raw);
    const values: Record<string, unknown> = {
      name: req.name,
      storage: req.storage,
      master: 0,
      config: config.toJson(),
      ...insertAudit(this.clock.format(new Date()), operator),
    };
    if (req.id !== null && req.id !== 0n) {
      values.id = req.id;
    }
    setIfNotNull(values, 'remark', req.remark);
    return this.repository.insert(this.manager, values);
  }

  /**
   * FileConfigServiceImpl#updateFileConfig：config 按库里原有的 storage 解析，但请求里的 storage 照样写入（与 Java 一致）；
   * master 不改，remark 为 null 时不写。
   */
  async updateFileConfig(operator: bigint | null, req: FileConfigSaveReqVO, raw: JavaValue): Promise<void> {
    const found = await this.validateFileConfigExists(req.id);
    const config = parseClientConfig(found.storage, raw);
    const values: Record<string, unknown> = {
      name: req.name,
      storage: req.storage,
      config: config.toJson(),
      ...this.audit(operator),
    };
    setIfNotNull(values, 'remark', req.remark);
    await this.repository.update(this.manager, [found.id], values);
  }

  /**
   * 主配置的切换与删除共用的守卫：在 READ COMMITTED 事务里按编号顺序锁住全部未删除的配置行，返回编号到行的映射。三个入口
   * 都先拿同一组锁，再在锁内判断目标是否存在、是否主配置，彼此串行，始终恰好留一条主配置（Java 在事务外判断，这里收紧，
   * 校验顺序与错误码不变）。
   */
  private async lockConfigs(manager: EntityManager): Promise<Map<bigint, FileConfigRow>> {
    const rows = await this.repository.lockAll(manager, this.clock);
    return new Map(rows.map((row) => [row.id, row]));
  }

  /** FileConfigServiceImpl#updateFileConfigMaster（事务）：先把所有未删除的配置置为非主配置，再把该配置置为主配置。 */
  async updateFileConfigMaster(operator: bigint | null, id: bigint): Promise<void> {
    await readCommittedTransaction(this.dataSource, async (manager) => {
      const found = (await this.lockConfigs(manager)).get(id);
      if (found === undefined) {
        throw exception(ErrorCodes.FILE_CONFIG_NOT_EXISTS);
      }
      parsedOf(found); // Java selectById 读出该行时解析 config
      await this.repository.update(manager, null, { master: 0, ...this.audit(operator) });
      await this.repository.update(manager, [id], { master: 1, ...this.audit(operator) });
    });
  }

  /** FileConfigServiceImpl#deleteFileConfig：主配置不允许删除。 */
  async deleteFileConfig(operator: bigint | null, id: bigint): Promise<void> {
    await readCommittedTransaction(this.dataSource, async (manager) => {
      const found = (await this.lockConfigs(manager)).get(id);
      if (found === undefined) {
        throw exception(ErrorCodes.FILE_CONFIG_NOT_EXISTS);
      }
      parsedOf(found); // 同上，先于主配置的判断
      if (found.master) {
        throw exception(ErrorCodes.FILE_CONFIG_DELETE_FAIL_MASTER);
      }
      await this.repository.deleteByIds(manager, [id], this.audit(operator));
    });
  }

  /**
   * FileConfigServiceImpl#deleteFileConfigList：先 selectByIds（空集合时 `IN ()`，按系统异常）；任一为主配置时整体拒绝；
   * 不存在的编号忽略。Java 读出这些行时逐行解析 config（失败按系统异常），这里同样在锁内检查。
   */
  async deleteFileConfigList(operator: bigint | null, ids: readonly bigint[], empty: boolean): Promise<void> {
    if (empty) {
      throw new SystemError('FileConfigMapper#selectByIds 的编号集合为空（IN ()）');
    }
    await readCommittedTransaction(this.dataSource, async (manager) => {
      const locked = await this.lockConfigs(manager);
      const rows = [...new Set(ids)].flatMap((id) => locked.get(id) ?? []).sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
      rows.forEach(parsedOf);
      if (rows.some((row) => row.master)) {
        throw exception(ErrorCodes.FILE_CONFIG_DELETE_FAIL_MASTER);
      }
      await this.repository.deleteByIds(manager, ids, this.audit(operator));
    });
  }

  /** FileConfigMapper#selectById，不存在为 null。 */
  async getFileConfig(id: bigint): Promise<FileConfigWithClient | null> {
    const row = await this.repository.selectById(this.manager, this.clock, id);
    return row === null ? null : parsedOf(row);
  }

  /** FileConfigMapper#selectPage。 */
  async getFileConfigPage(req: FileConfigPageQuery): Promise<PageResult<FileConfigWithClient>> {
    const page = await this.repository.selectPage(this.manager, this.clock, req);
    return { list: page.list.map(parsedOf), total: page.total };
  }

  /**
   * FileConfigServiceImpl#testFileConfig：用该配置上传一张测试图片到 `public/{UUID}.jpg`，返回 URL；不写 infra_file、
   * 不校验类型（DB 存储器会写一行 infra_file_content）。
   */
  async testFileConfig(operator: bigint | null, id: bigint): Promise<string> {
    await this.validateFileConfigExists(id);
    const client = await this.getFileClient(id);
    const path = `public/${randomUUID().replaceAll('-', '')}.jpg`;
    return client.upload(loadTestImage(), path, 'image/jpeg', operator);
  }

  /**
   * FileConfigServiceImpl#getFileClient：配置已删除时沿用本进程用过的客户端，它的文件仍能下载、删除；没有用过时 Java 的缓存
   * 加载得到 null（InvalidCacheLoadException），按系统异常。
   */
  async getFileClient(id: bigint): Promise<FileClient> {
    const found = await this.getFileConfig(id);
    if (found !== null) {
      return this.clientOf(found);
    }
    const used = this.usedClients.get(id);
    if (used === undefined) {
      throw new SystemError(`文件配置 ${id} 不存在，无法取得客户端`);
    }
    return this.newClient(id, used);
  }

  /** FileConfigServiceImpl#getMasterFileClient：selectByMaster 是 selectOne，没有或有多个主配置时按系统异常。 */
  async getMasterFileClient(): Promise<FileClient> {
    const rows = (await this.repository.selectMasters(this.manager, this.clock)).map(parsedOf);
    if (rows.length === 0) {
      throw new SystemError('没有主文件配置');
    }
    if (rows.length > 1) {
      throw new SystemError('有多个主文件配置');
    }
    return this.clientOf(rows[0]!);
  }

  /**
   * FileClientFactoryImpl#createOrUpdateFileClient：第一次按库里的 storage 选客户端，之后只换配置、不换客户端类型。配置为 null
   * 时 Java 空指针，按系统异常。
   */
  private clientOf({ row, config }: FileConfigWithClient): FileClient {
    if (config === null) {
      throw new SystemError(`文件配置 ${row.id} 的存储配置为空`);
    }
    const used = this.usedClients.get(row.id);
    if (used !== undefined) {
      used.config = config;
      return this.newClient(row.id, used);
    }
    const created = { storage: row.storage, config };
    if (config.storage !== row.storage) {
      throw new SystemError(`文件配置 ${row.id} 的存储器 ${row.storage} 与配置类型不一致`);
    }
    const client = this.newClient(row.id, created);
    this.usedClients.set(row.id, created);
    return client;
  }

  /**
   * 用过的客户端换成另一种配置类型后，Java 在重新初始化或使用时 ClassCastException，按系统异常。DBFileClient 除外：它初始化、
   * 读取、删除都不看配置，只有上传写入内容后拼地址时才出错。
   */
  private newClient(id: bigint, { storage, config }: UsedClient): FileClient {
    if (config.storage !== storage) {
      if (storage === FileStorage.DB) {
        return new DbFileClient(id, null, this.manager, this.contents, this.clock);
      }
      throw new SystemError(`文件配置 ${id} 的存储器 ${storage} 与配置类型不一致`);
    }
    return newFileClient(id, config, this.manager, this.contents, this.clock);
  }

  private async validateFileConfigExists(id: bigint | null): Promise<FileConfigRow> {
    if (id === null) {
      throw exception(ErrorCodes.FILE_CONFIG_NOT_EXISTS);
    }
    const found = await this.getFileConfig(id);
    if (found === null) {
      throw exception(ErrorCodes.FILE_CONFIG_NOT_EXISTS);
    }
    return found.row;
  }
}
