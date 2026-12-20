/**
 * 站内信模板（NotifyTemplateServiceImpl）。Java 按编码取模板时经 Redis 缓存（@Cacheable notify_template），模板的修改、
 * 删除清空整个缓存；这里每次查库，经接口的读写结果相同（nodejs/AGENTS.md 第 13 节）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import { ErrorCodes } from '../enums/error-code.js';
import { encodeParams, parseTemplateContentParams } from './notify-params.js';
import type { NotifyTemplateSaveReqVO } from './notify.dto.js';
import { type NotifyTemplate, type NotifyTemplatePageQuery, NotifyTemplateRepository } from './notify-template.repository.js';

/** 请求已通过 @NotNull、@NotEmpty 校验，字段不会是 null；走到这里为 null 是装配错误。 */
function present<T>(value: T | null, field: string): T {
  if (value === null) {
    throw new SystemError(`站内信模板的 ${field} 为 null`);
  }
  return value;
}

@Injectable()
export class NotifyTemplateService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(NotifyTemplateRepository) private readonly repository: NotifyTemplateRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /** NotifyTemplateServiceImpl#createNotifyTemplate：请求里带 id 时照写（BeanUtils 同名复制），参数名从内容解析。 */
  async createNotifyTemplate(operator: bigint | null, req: NotifyTemplateSaveReqVO): Promise<bigint> {
    await this.validateNotifyTemplateCodeDuplicate(null, present(req.code, 'code'));
    const values: Record<string, unknown> = {
      name: req.name,
      code: req.code,
      type: req.type,
      nickname: req.nickname,
      content: req.content,
      params: encodeParams(parseTemplateContentParams(present(req.content, 'content'))),
      status: req.status,
      ...insertAudit(this.clock.format(new Date()), operator),
    };
    setIfNotNull(values, 'remark', req.remark);
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insert(this.manager, values));
  }

  /**
   * NotifyTemplateServiceImpl#updateNotifyTemplate：id 为 null 时 selectById 查不到，报模板不存在；remark 为 null 时不写。
   */
  async updateNotifyTemplate(operator: bigint | null, req: NotifyTemplateSaveReqVO): Promise<void> {
    if (req.id === null) {
      throw exception(ErrorCodes.NOTIFY_TEMPLATE_NOT_EXISTS);
    }
    await this.validateNotifyTemplateExists(req.id);
    await this.validateNotifyTemplateCodeDuplicate(req.id, present(req.code, 'code'));
    const values: Record<string, unknown> = {
      name: req.name,
      code: req.code,
      type: req.type,
      nickname: req.nickname,
      content: req.content,
      params: encodeParams(parseTemplateContentParams(present(req.content, 'content'))),
      status: req.status,
      ...updateAudit(this.clock.format(new Date()), operator),
    };
    setIfNotNull(values, 'remark', req.remark);
    await this.repository.updateById(this.manager, req.id, values);
  }

  /** NotifyTemplateServiceImpl#deleteNotifyTemplate：deleteById 逻辑删除，同时写 updater 与 update_time。 */
  async deleteNotifyTemplate(operator: bigint | null, id: bigint): Promise<void> {
    await this.validateNotifyTemplateExists(id);
    await this.repository.deleteByIds(this.manager, [id], updateAudit(this.clock.format(new Date()), operator));
  }

  /** NotifyTemplateServiceImpl#deleteNotifyTemplateList：deleteByIds，不校验是否存在；null 成员匹配不到行。 */
  async deleteNotifyTemplateList(operator: bigint | null, ids: readonly bigint[]): Promise<void> {
    await this.repository.deleteByIds(this.manager, ids, updateAudit(this.clock.format(new Date()), operator));
  }

  /** NotifyTemplateServiceImpl#getNotifyTemplate。 */
  getNotifyTemplate(id: bigint): Promise<NotifyTemplate | null> {
    return this.repository.selectById(this.manager, this.clock, id);
  }

  /**
   * NotifyTemplateMapper#selectByCode（selectOne）：多于一行未删除的同编码模板时按系统异常（Java TooManyResultsException）。
   */
  async getNotifyTemplateByCode(code: string): Promise<NotifyTemplate | null> {
    const rows = await this.repository.selectByCode(this.manager, this.clock, code, 2);
    if (rows.length > 1) {
      throw new SystemError(`有多个未删除的站内信模板编码 ${JSON.stringify(code)}（selectOne 返回多行）`);
    }
    return rows[0] ?? null;
  }

  /** NotifyTemplateServiceImpl#getNotifyTemplatePage。 */
  getNotifyTemplatePage(req: NotifyTemplatePageQuery): Promise<PageResult<NotifyTemplate>> {
    return this.repository.selectPage(this.manager, this.clock, req);
  }

  /** NotifyTemplateServiceImpl#getNotifyTemplateListByStatus。 */
  getNotifyTemplateListByStatus(status: number): Promise<NotifyTemplate[]> {
    return this.repository.selectListByStatus(this.manager, this.clock, status);
  }

  private async validateNotifyTemplateExists(id: bigint): Promise<void> {
    if ((await this.getNotifyTemplate(id)) === null) {
      throw exception(ErrorCodes.NOTIFY_TEMPLATE_NOT_EXISTS);
    }
  }

  /** 管理侧查重取主键最小的一行（nodejs/AGENTS.md 第 13 节「管理侧唯一性校验」，同 Go），不像 Java selectOne 在多行时报错。 */
  private async validateNotifyTemplateCodeDuplicate(id: bigint | null, code: string): Promise<void> {
    const [found] = await this.repository.selectByCode(this.manager, this.clock, code, 1);
    if (found === undefined) {
      return;
    }
    if (id === null || found.id !== id) {
      throw exception(ErrorCodes.NOTIFY_TEMPLATE_CODE_DUPLICATE, code);
    }
  }
}
