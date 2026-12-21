/**
 * 字典数据来源的 system 实现（`DictDataApiImpl#getDictDataList`）：framework 的 `DictFrameworkUtils`（Excel 字典列）经
 * `DICT_DATA_SOURCE` 取数。该字典类型全部状态的数据，按 sort 排序（`DictService#getDictDataListByDictType`）。
 */
import { Inject, Injectable } from '@nestjs/common';

import type { DictDataItem, DictDataSource } from '../../framework/dict/dict-data-source.js';
import { DictService } from './dict.service.js';

@Injectable()
export class SystemDictDataSource implements DictDataSource {
  constructor(@Inject(DictService) private readonly dicts: DictService) {}

  async getDictDataList(dictType: string): Promise<readonly DictDataItem[]> {
    const rows = await this.dicts.getDictDataListByDictType(dictType);
    return rows.map((row) => ({ value: row.value, label: row.label }));
  }
}
