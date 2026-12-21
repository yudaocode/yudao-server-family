/**
 * 字典标签与值的互查（Java `DictFrameworkUtils`），供 Excel 的字典列（`DictConvert`）使用。
 *
 * 与 Java 的差异：Java 把每个字典类型的数据在本进程缓存 1 分钟；这里不跨请求缓存，一次导出或导入内同一个字典类型只查一次
 * （{@link DictSession}），字典改动立即生效（同 `system/dict/dict.service.ts`、Go、Rust）。
 */
import { Inject, Injectable } from '@nestjs/common';

import { DICT_DATA_SOURCE, type DictDataItem, type DictDataSource } from './dict-data-source.js';

/** 字典列接受的字段值：Java `String.valueOf(object)` 的几种来源（Integer、Long、Boolean、String）。 */
export type DictValue = string | number | bigint | boolean;

/** 一次导出或导入内的字典查找：按字典类型缓存数据，查找规则同 `DictFrameworkUtils`。 */
export class DictSession {
  private readonly cache = new Map<string, Promise<readonly DictDataItem[]>>();

  constructor(private readonly source: DictDataSource) {}

  private list(dictType: string): Promise<readonly DictDataItem[]> {
    let cached = this.cache.get(dictType);
    if (cached === undefined) {
      cached = this.source.getDictDataList(dictType);
      this.cache.set(dictType, cached);
      // 失败不缓存，下一次重新取（同时避免未处理的拒绝）
      cached.catch(() => this.cache.delete(dictType));
    }
    return cached;
  }

  /** `DictFrameworkUtils#parseDictDataLabel`：第一条值（按字符串）相等的数据的标签，找不到为 null。 */
  async parseDictDataLabel(dictType: string, value: DictValue): Promise<string | null> {
    const text = String(value);
    return (await this.list(dictType)).find((data) => data.value === text)?.label ?? null;
  }

  /** `DictFrameworkUtils#parseDictDataValue`：第一条标签相等的数据的值，找不到为 null（标签为 null 时 Java 也找不到）。 */
  async parseDictDataValue(dictType: string, label: string | null): Promise<string | null> {
    if (label === null) {
      return null;
    }
    return (await this.list(dictType)).find((data) => data.label === label)?.value ?? null;
  }
}

@Injectable()
export class DictFrameworkUtils {
  constructor(@Inject(DICT_DATA_SOURCE) private readonly source: DictDataSource) {}

  /** 为一次导出或导入新建字典查找（请求内缓存）。 */
  session(): DictSession {
    return new DictSession(this.source);
  }
}
