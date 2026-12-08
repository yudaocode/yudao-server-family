/**
 * 数据源配置（DataSourceConfigServiceImpl）。密码按 EncryptTypeHandler 加密存储，读取时解密，响应不含密码。编号 0 是本服务
 * 连接的主库，不落库。保存的配置只用于展示与代码生成选择，本服务不会切换到这些数据源。
 */
import { Inject, Injectable } from '@nestjs/common';
import type { Connection } from 'mysql2/promise';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, insertedId, putRequestedId, updateAudit } from '../../framework/db/columns.js';
import { Encryptor } from '../../framework/db/encryptor.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/exception/service-exception.js';
import { ErrorCodes } from '../error-code.js';
import { DataSourceConfigRepository, type DataSourceConfigRow } from './data-source-config.repository.js';
import type { DataSourceConfigSaveReqVO } from './data-source-config.dto.js';
import { isConnectionOk, masterDataSource, openJdbc } from './jdbc.js';

/** 本服务的 YUDAO_DATABASE_URL（字符串），由 app.module 提供。 */
export const MASTER_DATABASE_URL = Symbol('MASTER_DATABASE_URL');

/** 主库的编号（DataSourceConfigDO.ID_MASTER）。 */
export const DATA_SOURCE_ID_MASTER = 0n;

/** 主库名（spring.datasource.dynamic.primary 的默认值）。 */
const MASTER_NAME = 'master';

/** 解密后的数据源配置。主库没有密码与创建时间。 */
export interface DataSourceConfig {
  id: bigint;
  name: string;
  url: string;
  username: string;
  password: string | null;
  createTime: Date | null;
}

/** 请求已通过 @NotNull 校验，字段不会是 null；走到这里为 null 是装配错误。 */
function present<T>(value: T | null, field: string): T {
  if (value === null) {
    throw new SystemError(`数据源配置的 ${field} 为 null`);
  }
  return value;
}

@Injectable()
export class DataSourceConfigService {
  private readonly master: DataSourceConfig | null;

  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(DataSourceConfigRepository) private readonly repository: DataSourceConfigRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
    @Inject(Encryptor) private readonly encryptor: Encryptor,
    @Inject(MASTER_DATABASE_URL) masterUrl: string,
  ) {
    const master = masterDataSource(masterUrl);
    this.master =
      master === null
        ? null
        : { id: DATA_SOURCE_ID_MASTER, name: MASTER_NAME, url: master.url, username: master.username, password: null, createTime: null };
  }

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /** EncryptTypeHandler#getNullableResult：读到的密码解密，NULL 仍为 null；密文不合法时按系统异常。 */
  private decrypt(row: DataSourceConfigRow): DataSourceConfig {
    return {
      id: row.id,
      name: row.name,
      url: row.url,
      username: row.username,
      password: row.password === null ? null : this.encryptor.decryptStr(row.password),
      createTime: row.createTime,
    };
  }

  private async selectById(id: bigint): Promise<DataSourceConfig | null> {
    const row = await this.repository.selectById(this.manager, this.clock, id);
    return row === null ? null : this.decrypt(row);
  }

  /**
   * DataSourceConfigServiceImpl#createDataSourceConfig：先校验能连上再插入。请求里带 id 时照写（BeanUtils.toBean 同名映射），
   * 为 null 或 0 时自增。
   */
  async createDataSourceConfig(operator: bigint | null, req: DataSourceConfigSaveReqVO): Promise<bigint> {
    await this.validateConnectionOk(req);
    const values: Record<string, unknown> = {
      name: req.name,
      url: req.url,
      username: req.username,
      password: this.encryptor.encryptBase64(present(req.password, 'password')),
      ...insertAudit(this.clock.format(new Date()), operator),
    };
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insert(this.manager, values));
  }

  /** DataSourceConfigServiceImpl#updateDataSourceConfig：先校验存在（id 为 null 时同样不存在），再校验能连上，四个字段全部写入。 */
  async updateDataSourceConfig(operator: bigint | null, req: DataSourceConfigSaveReqVO): Promise<void> {
    const id = await this.validateDataSourceConfigExists(req.id);
    await this.validateConnectionOk(req);
    await this.repository.updateById(this.manager, id, {
      name: req.name,
      url: req.url,
      username: req.username,
      password: this.encryptor.encryptBase64(present(req.password, 'password')),
      ...updateAudit(this.clock.format(new Date()), operator),
    });
  }

  /** DataSourceConfigServiceImpl#deleteDataSourceConfig：deleteById 同时写 updater、update_time。 */
  async deleteDataSourceConfig(operator: bigint | null, id: bigint): Promise<void> {
    await this.validateDataSourceConfigExists(id);
    await this.repository.deleteByIds(this.manager, [id], updateAudit(this.clock.format(new Date()), operator));
  }

  /** DataSourceConfigServiceImpl#deleteDataSourceConfigList：直接 deleteByIds，不存在的编号与 null 成员匹配不到行，空集合不执行。 */
  async deleteDataSourceConfigList(operator: bigint | null, ids: readonly bigint[]): Promise<void> {
    await this.repository.deleteByIds(this.manager, ids, updateAudit(this.clock.format(new Date()), operator));
  }

  /** DataSourceConfigServiceImpl#getDataSourceConfig：编号 0 为主库，其余从库里读（不存在为 null）。 */
  getDataSourceConfig(id: bigint): Promise<DataSourceConfig | null> {
    if (id === DATA_SOURCE_ID_MASTER) {
      return Promise.resolve(this.master);
    }
    return this.selectById(id);
  }

  /** DataSourceConfigServiceImpl#getDataSourceConfigList：主库在前，其余按编号顺序。 */
  async getDataSourceConfigList(): Promise<DataSourceConfig[]> {
    const rows = await this.repository.selectList(this.manager, this.clock);
    const result = rows.map((row) => this.decrypt(row));
    return this.master === null ? result : [this.master, ...result];
  }

  /**
   * 打开数据源的连接，供代码生成读取表结构（Java DatabaseTableServiceImpl 每次新建 JDBC 连接）。配置不存在时按系统异常
   * （hutool Assert.notNull 的 IllegalArgumentException）。主库返回 null，由调用方使用本服务的数据源；其它数据源新建连接，
   * 用完由调用方关闭。
   */
  async openDataSource(id: bigint): Promise<Connection | null> {
    const config = await this.getDataSourceConfig(id);
    if (config === null) {
      throw new SystemError(`数据源(${id}) 不存在！`);
    }
    if (id === DATA_SOURCE_ID_MASTER) {
      return null;
    }
    return openJdbc(config.url, config.username, config.password ?? '');
  }

  private async validateDataSourceConfigExists(id: bigint | null): Promise<bigint> {
    if (id === null || (await this.selectById(id)) === null) {
      throw exception(ErrorCodes.DATA_SOURCE_CONFIG_NOT_EXISTS);
    }
    return id;
  }

  private async validateConnectionOk(req: DataSourceConfigSaveReqVO): Promise<void> {
    const ok = await isConnectionOk(present(req.url, 'url'), present(req.username, 'username'), present(req.password, 'password'));
    if (!ok) {
      throw exception(ErrorCodes.DATA_SOURCE_CONFIG_NOT_OK);
    }
  }
}
