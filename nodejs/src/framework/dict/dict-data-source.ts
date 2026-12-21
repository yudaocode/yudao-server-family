/**
 * 字典数据的来源接口（Java `DictDataCommonApi`）。framework 不引用 system，字典表在 system 里，由 system 实现这个接口，
 * 以 {@link DICT_DATA_SOURCE} 令牌提供给 `DictFrameworkUtils`（`app.module.ts` 装配）。
 */

/** 字典数据的值与标签（Java `DictDataRespDTO` 里 Excel 字典列用到的两个字段）。 */
export interface DictDataItem {
  readonly value: string;
  readonly label: string;
}

export interface DictDataSource {
  /**
   * `DictDataCommonApi#getDictDataList`：该字典类型的全部字典数据（不看状态，也不看字典类型本身的状态），
   * 按 sort 升序，同 sort 保持查询顺序（主键升序）。
   */
  getDictDataList(dictType: string): Promise<readonly DictDataItem[]>;
}

/** Nest 注入令牌。 */
export const DICT_DATA_SOURCE = Symbol('DICT_DATA_SOURCE');
