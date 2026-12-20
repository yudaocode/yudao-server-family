/**
 * 字典类型与字典数据（DictTypeServiceImpl、DictDataServiceImpl）。
 *
 * 与 Java 的差异：Java 的 DictFrameworkUtils 把字典数据在本进程缓存 1 分钟（@InDict 校验、字典标签解析用），
 * 这里每次查库，字典变更立即生效（与 Go、Rust 一致）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, invalidParam, SystemError } from '../../framework/common/exception/service-exception.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ErrorCodes } from '../enums/error-code.js';
import type { DictDataSaveReqVO, DictTypeSaveReqVO } from './dict.dto.js';
import { type DictData, type DictDataPageQuery, DictRepository, type DictType, type DictTypePageQuery } from './dict.repository.js';

/** LocalDateTimeUtils.EMPTY：1970-01-01 00:00:00（服务端时区的本地时间）。 */
const EMPTY_TIME = '1970-01-01 00:00:00';

/** Java 的 String 比较（按 UTF-16 码元），用于 Comparator.comparing(DictDataDO::getDictType)。 */
function compareJavaString(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

@Injectable()
export class DictService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(DictRepository) private readonly repository: DictRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  private now(): string {
    return this.clock.format(new Date());
  }

  // ---------- 字典类型 ----------

  getDictTypePage(req: DictTypePageQuery): Promise<PageResult<DictType>> {
    return this.repository.selectTypePage(this.manager, this.clock, req);
  }

  getDictType(id: bigint): Promise<DictType | null> {
    return this.repository.selectFirstType(this.manager, this.clock, 'id', id);
  }

  getDictTypeByType(type: string): Promise<DictType | null> {
    return this.repository.selectFirstType(this.manager, this.clock, 'type', type);
  }

  /** DictTypeServiceImpl#getDictTypeList：全部字典类型（不看状态）。 */
  getDictTypeList(): Promise<DictType[]> {
    return this.repository.selectAllTypes(this.manager, this.clock);
  }

  /** DictTypeServiceImpl#createDictType：deleted_time 写 1970-01-01（唯一索引含 deleted_time）。 */
  async createDictType(operator: bigint | null, req: DictTypeSaveReqVO): Promise<bigint> {
    await this.validateDictTypeNameUnique(null, req.name ?? '');
    await this.validateDictTypeUnique(null, req.type ?? '');
    const values: Record<string, unknown> = {
      name: req.name,
      type: req.type,
      status: req.status,
      deleted_time: EMPTY_TIME,
      ...insertAudit(this.now(), operator),
    };
    setIfNotNull(values, 'remark', req.remark);
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insertType(this.manager, values));
  }

  /** DictTypeServiceImpl#updateDictType。 */
  async updateDictType(operator: bigint | null, req: DictTypeSaveReqVO): Promise<void> {
    if (req.id !== null && (await this.getDictType(req.id)) === null) {
      throw exception(ErrorCodes.DICT_TYPE_NOT_EXISTS);
    }
    await this.validateDictTypeNameUnique(req.id, req.name ?? '');
    await this.validateDictTypeUnique(req.id, req.type ?? '');
    if (req.id === null) {
      return;
    }
    const values: Record<string, unknown> = {
      name: req.name,
      type: req.type,
      status: req.status,
      ...updateAudit(this.now(), operator),
    };
    setIfNotNull(values, 'remark', req.remark);
    await this.repository.updateTypeById(this.manager, req.id, values);
  }

  /** DictTypeServiceImpl#deleteDictType。 */
  async deleteDictType(id: bigint): Promise<void> {
    const found = await this.getDictType(id);
    if (found === null) {
      throw exception(ErrorCodes.DICT_TYPE_NOT_EXISTS);
    }
    if ((await this.repository.countDataByType(this.manager, found.type)) > 0n) {
      throw exception(ErrorCodes.DICT_TYPE_HAS_CHILDREN);
    }
    await this.repository.updateTypeToDelete(this.manager, id, this.now());
  }

  /**
   * DictTypeServiceImpl#deleteDictTypeList：先 selectByIds（空集合时 MyBatis 生成 `IN ()`，按系统异常），存在的类型
   * 有字典数据时拒绝；之后对每个编号执行原生删除（null 成员按 id = NULL 匹配不到行，这里直接跳过）。
   */
  async deleteDictTypeList(ids: readonly bigint[], empty: boolean): Promise<void> {
    if (empty) {
      throw new SystemError('DictTypeMapper#selectByIds 的编号集合为空（IN ()）');
    }
    const types = ids.length === 0 ? [] : await this.repository.selectTypesByIds(this.manager, this.clock, ids);
    for (const type of types) {
      if ((await this.repository.countDataByType(this.manager, type.type)) > 0n) {
        throw exception(ErrorCodes.DICT_TYPE_HAS_CHILDREN);
      }
    }
    const now = this.now();
    for (const id of ids) {
      await this.repository.updateTypeToDelete(this.manager, id, now);
    }
  }

  private async validateDictTypeNameUnique(id: bigint | null, name: string): Promise<void> {
    const found = await this.repository.selectFirstType(this.manager, this.clock, 'name', name);
    if (found !== null && (id === null || found.id !== id)) {
      throw exception(ErrorCodes.DICT_TYPE_NAME_DUPLICATE);
    }
  }

  private async validateDictTypeUnique(id: bigint | null, type: string): Promise<void> {
    if (type === '') {
      return;
    }
    const found = await this.getDictTypeByType(type);
    if (found !== null && (id === null || found.id !== id)) {
      throw exception(ErrorCodes.DICT_TYPE_TYPE_DUPLICATE);
    }
  }

  // ---------- 字典数据 ----------

  /** DictDataServiceImpl#getDictDataList(status, dictType)：按字典类型、sort 稳定排序。 */
  async getDictDataList(status: number | null, dictType: string | null): Promise<DictData[]> {
    const rows = await this.repository.selectDataList(this.manager, this.clock, status, dictType);
    return rows.sort((a, b) => compareJavaString(a.dictType, b.dictType) || a.sort - b.sort);
  }

  /** DictDataServiceImpl#getDictDataListByDictType：该类型全部状态的数据，按 sort 稳定排序。 */
  async getDictDataListByDictType(dictType: string, manager?: EntityManager): Promise<DictData[]> {
    const rows = await this.repository.selectDataList(manager ?? this.manager, this.clock, null, dictType);
    return rows.sort((a, b) => a.sort - b.sort);
  }

  getDictDataPage(req: DictDataPageQuery): Promise<PageResult<DictData>> {
    return this.repository.selectDataPage(this.manager, this.clock, req);
  }

  getDictData(id: bigint): Promise<DictData | null> {
    return this.repository.selectFirstData(this.manager, this.clock, { id });
  }

  /** DictDataServiceImpl#createDictData：插入时跳过 null 字段（color_type、css_class 取列默认值 ''）。 */
  async createDictData(operator: bigint | null, req: DictDataSaveReqVO): Promise<bigint> {
    await this.validateDictTypeExists(req.dictType ?? '');
    await this.validateDictDataValueUnique(null, req.dictType ?? '', req.value ?? '');
    const values: Record<string, unknown> = {
      sort: req.sort,
      label: req.label,
      value: req.value,
      dict_type: req.dictType,
      status: req.status,
      ...insertAudit(this.now(), operator),
    };
    setIfNotNull(values, 'color_type', req.colorType);
    setIfNotNull(values, 'css_class', req.cssClass);
    setIfNotNull(values, 'remark', req.remark);
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insertData(this.manager, values));
  }

  /** DictDataServiceImpl#updateDictData：css_class 是 FieldStrategy.ALWAYS，为 null 时也写入。 */
  async updateDictData(operator: bigint | null, req: DictDataSaveReqVO): Promise<void> {
    if (req.id !== null && (await this.getDictData(req.id)) === null) {
      throw exception(ErrorCodes.DICT_DATA_NOT_EXISTS);
    }
    await this.validateDictTypeExists(req.dictType ?? '');
    await this.validateDictDataValueUnique(req.id, req.dictType ?? '', req.value ?? '');
    if (req.id === null) {
      return;
    }
    const values: Record<string, unknown> = {
      sort: req.sort,
      label: req.label,
      value: req.value,
      dict_type: req.dictType,
      status: req.status,
      css_class: req.cssClass,
      ...updateAudit(this.now(), operator),
    };
    setIfNotNull(values, 'color_type', req.colorType);
    setIfNotNull(values, 'remark', req.remark);
    await this.repository.updateDataById(this.manager, req.id, values);
  }

  /** DictDataServiceImpl#deleteDictData。 */
  async deleteDictData(operator: bigint | null, id: bigint): Promise<void> {
    if ((await this.getDictData(id)) === null) {
      throw exception(ErrorCodes.DICT_DATA_NOT_EXISTS);
    }
    await this.repository.deleteDataByIds(this.manager, [id], updateAudit(this.now(), operator));
  }

  /** DictDataServiceImpl#deleteDictDataList：不校验是否存在；null 成员匹配不到行。 */
  async deleteDictDataList(operator: bigint | null, ids: readonly bigint[]): Promise<void> {
    await this.repository.deleteDataByIds(this.manager, ids, updateAudit(this.now(), operator));
  }

  private async validateDictDataValueUnique(id: bigint | null, dictType: string, value: string): Promise<void> {
    const found = await this.repository.selectFirstData(this.manager, this.clock, { dict_type: dictType, value });
    if (found !== null && (id === null || found.id !== id)) {
      throw exception(ErrorCodes.DICT_DATA_VALUE_DUPLICATE);
    }
  }

  private async validateDictTypeExists(dictType: string): Promise<void> {
    const found = await this.getDictTypeByType(dictType);
    if (found === null) {
      throw exception(ErrorCodes.DICT_TYPE_NOT_EXISTS);
    }
    if (found.status !== CommonStatus.ENABLE) {
      throw exception(ErrorCodes.DICT_TYPE_NOT_ENABLE);
    }
  }

  // ---------- 供其它模块使用（DictFrameworkUtils，不缓存） ----------

  /**
   * `@InDict(type)` 校验：值为 null 时通过；与该类型任一字典值忽略大小写相等时通过；否则「请求参数不正确:必须在指定范围
   * [v1, v2]」（message 可覆盖默认文案，其中的 {value} 换成值列表）。
   */
  async validateInDict(dictType: string, value: number | null, message = '必须在指定范围 {value}'): Promise<void> {
    if (value === null) {
      return;
    }
    const rows = await this.getDictDataListByDictType(dictType);
    const text = String(value).toLowerCase();
    if (rows.some((row) => row.value.toLowerCase() === text)) {
      return;
    }
    throw invalidParam(message.replaceAll('{value}', `[${rows.map((row) => row.value).join(', ')}]`));
  }

  /** DictFrameworkUtils#parseDictDataLabel：找不到时为 null。 */
  async parseDictDataLabel(dictType: string, value: string, manager?: EntityManager): Promise<string | null> {
    const rows = await this.getDictDataListByDictType(dictType, manager);
    return rows.find((row) => row.value === value)?.label ?? null;
  }
}
