/** 字典类型、字典数据的导出（DictTypeController#export、DictDataController#export）。 */
import type { ExcelSheetDef, ExcelWriteContext } from '../../framework/excel/excel-column.js';
import { dictColumn, integerColumn, longColumn, stringColumn } from '../../framework/excel/excel-column.js';
import { exportPageExcel } from '../../framework/excel/excel-export.js';
import type { ExcelDownload } from '../../framework/excel/excel-writer.js';
import { ExcelDictTypes } from '../enums/excel-dict-types.js';
import type { DictData, DictDataPageQuery, DictType, DictTypePageQuery } from './dict.repository.js';
import type { DictService } from './dict.service.js';

/** DictTypeRespVO：`字典类型.xls`，工作表「数据」。 */
export const DICT_TYPE_EXCEL: ExcelSheetDef<DictType> = {
  fileName: '字典类型.xls',
  sheetName: '数据',
  columns: [
    longColumn('字典主键', (row) => row.id),
    stringColumn('字典名称', (row) => row.name),
    stringColumn('字典类型', (row) => row.type),
    dictColumn('状态', ExcelDictTypes.COMMON_STATUS, (row) => row.status),
  ],
};

/** DictDataRespVO：`字典数据.xls`，工作表「数据」。 */
export const DICT_DATA_EXCEL: ExcelSheetDef<DictData> = {
  fileName: '字典数据.xls',
  sheetName: '数据',
  columns: [
    longColumn('字典编码', (row) => row.id),
    integerColumn('字典排序', (row) => row.sort),
    stringColumn('字典标签', (row) => row.label),
    stringColumn('字典键值', (row) => row.value),
    stringColumn('字典类型', (row) => row.dictType),
    dictColumn('状态', ExcelDictTypes.COMMON_STATUS, (row) => row.status),
  ],
};

/** `GET /system/dict-type/export-excel`：权限 system:dict:query，`@Valid DictTypePageReqVO`。 */
export function exportDictTypeExcel(
  dicts: Pick<DictService, 'getDictTypePage'>,
  query: DictTypePageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(DICT_TYPE_EXCEL, query, (q) => dicts.getDictTypePage(q), context);
}

/** `GET /system/dict-data/export-excel`：权限 system:dict:export，`@Valid DictDataPageReqVO`。 */
export function exportDictDataExcel(
  dicts: Pick<DictService, 'getDictDataPage'>,
  query: DictDataPageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(DICT_DATA_EXCEL, query, (q) => dicts.getDictDataPage(q), context);
}
