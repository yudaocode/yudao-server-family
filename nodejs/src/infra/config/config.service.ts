/**
 * 参数配置（ConfigServiceImpl）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import type { PageResult } from '../../framework/db/where.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/exception/service-exception.js';
import { ConfigType } from '../enums.js';
import { ErrorCodes } from '../error-code.js';
import type { ConfigSaveReqVO } from './config.dto.js';
import { type Config, type ConfigPageQuery, ConfigRepository } from './config.repository.js';

/** bit(1) 列的写入值。 */
function bit(value: boolean | null): number {
  return value === true ? 1 : 0;
}

@Injectable()
export class ConfigService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(ConfigRepository) private readonly repository: ConfigRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /**
   * ConfigServiceImpl#createConfig：新建的配置固定为自定义类型。请求里带 id 时照写（ConfigConvert 同名映射，
   * MyBatis-Plus 自增主键非 null 时写入该列；主键冲突按系统异常），不带或为 0 时自增。
   */
  async createConfig(operator: bigint | null, req: ConfigSaveReqVO): Promise<bigint> {
    await this.validateConfigKeyUnique(null, req.key ?? '');
    const values: Record<string, unknown> = {
      category: req.category,
      type: ConfigType.CUSTOM,
      name: req.name,
      config_key: req.key,
      value: req.value,
      visible: bit(req.visible),
      ...insertAudit(this.clock.format(new Date()), operator),
    };
    if (req.id !== null && req.id !== 0n) {
      values.id = req.id;
    }
    setIfNotNull(values, 'remark', req.remark);
    const id = await this.repository.insert(this.manager, values);
    return req.id !== null && req.id !== 0n ? req.id : id;
  }

  /**
   * ConfigServiceImpl#updateConfig：id 为 null 时跳过存在校验，updateById 也不更新任何行；类型不随请求修改，
   * remark 为 null 时不写。
   */
  async updateConfig(operator: bigint | null, req: ConfigSaveReqVO): Promise<void> {
    await this.validateConfigExists(req.id);
    await this.validateConfigKeyUnique(req.id, req.key ?? '');
    if (req.id === null) {
      return;
    }
    const values: Record<string, unknown> = {
      category: req.category,
      name: req.name,
      config_key: req.key,
      value: req.value,
      visible: bit(req.visible),
      ...updateAudit(this.clock.format(new Date()), operator),
    };
    setIfNotNull(values, 'remark', req.remark);
    await this.repository.updateById(this.manager, req.id, values);
  }

  /** ConfigServiceImpl#deleteConfig：系统内置的配置不允许删除。 */
  async deleteConfig(operator: bigint | null, id: bigint): Promise<void> {
    const found = await this.validateConfigExists(id);
    if (found?.type === ConfigType.SYSTEM) {
      throw exception(ErrorCodes.CONFIG_CAN_NOT_DELETE_SYSTEM_TYPE);
    }
    await this.repository.deleteByIds(this.manager, [id], updateAudit(this.clock.format(new Date()), operator));
  }

  /**
   * ConfigServiceImpl#deleteConfigList：先 selectByIds（空集合时 MyBatis 生成 `IN ()`，按系统异常）；任一为系统内置时
   * 整体拒绝；不存在的编号忽略；null 成员匹配不到行。
   */
  async deleteConfigList(operator: bigint | null, ids: readonly bigint[], empty: boolean): Promise<void> {
    if (empty) {
      throw new SystemError('ConfigMapper#selectByIds 的编号集合为空（IN ()）');
    }
    const rows = await this.repository.selectByIds(this.manager, this.clock, ids);
    if (rows.some((row) => row.type === ConfigType.SYSTEM)) {
      throw exception(ErrorCodes.CONFIG_CAN_NOT_DELETE_SYSTEM_TYPE);
    }
    await this.repository.deleteByIds(this.manager, ids, updateAudit(this.clock.format(new Date()), operator));
  }

  /** ConfigServiceImpl#getConfig。 */
  async getConfig(id: bigint): Promise<Config | null> {
    return (await this.repository.selectBy(this.manager, this.clock, 'id', id, 1))[0] ?? null;
  }

  /**
   * ConfigMapper#selectByKey（MyBatis-Plus selectOne）：多于一行未删除的同 key 配置时按系统异常
   * （Java TooManyResultsException）。
   */
  async getConfigByKey(key: string): Promise<Config | null> {
    const rows = await this.repository.selectBy(this.manager, this.clock, 'config_key', key, 2);
    if (rows.length > 1) {
      throw new SystemError(`有多个未删除的参数配置 key ${JSON.stringify(key)}`);
    }
    return rows[0] ?? null;
  }

  /** ConfigServiceImpl#getConfigPage。 */
  getConfigPage(req: ConfigPageQuery): Promise<PageResult<Config>> {
    return this.repository.selectPage(this.manager, this.clock, req);
  }

  private async validateConfigExists(id: bigint | null): Promise<Config | null> {
    if (id === null) {
      return null;
    }
    const found = await this.getConfig(id);
    if (found === null) {
      throw exception(ErrorCodes.CONFIG_NOT_EXISTS);
    }
    return found;
  }

  /** 管理侧查重取第一行。 */
  private async validateConfigKeyUnique(id: bigint | null, key: string): Promise<void> {
    const found = (await this.repository.selectBy(this.manager, this.clock, 'config_key', key, 1))[0];
    if (found !== undefined && (id === null || found.id !== id)) {
      throw exception(ErrorCodes.CONFIG_KEY_DUPLICATE);
    }
  }
}
