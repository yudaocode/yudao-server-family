/** 参数配置导出（ConfigController#exportConfig，ConfigRespVO）。 */
import type { ExcelSheetDef, ExcelWriteContext } from '../../framework/excel/excel-column.js';
import { dateTimeColumn, dictColumn, longColumn, stringColumn } from '../../framework/excel/excel-column.js';
import { exportPageExcel } from '../../framework/excel/excel-export.js';
import type { ExcelDownload } from '../../framework/excel/excel-writer.js';
import { InfraExcelDictTypes } from '../enums/excel-dict-types.js';
import type { Config, ConfigPageQuery } from './config.repository.js';
import type { ConfigService } from './config.service.js';

/** `参数配置.xls`，工作表「数据」。「是否可见」是 Boolean 字段，按 `String.valueOf` 的 true、false 找字典标签。 */
export const CONFIG_EXCEL: ExcelSheetDef<Config> = {
  fileName: '参数配置.xls',
  sheetName: '数据',
  columns: [
    longColumn('参数配置序号', (row) => row.id),
    stringColumn('参数分类', (row) => row.category),
    stringColumn('参数名称', (row) => row.name),
    stringColumn('参数键名', (row) => row.configKey),
    stringColumn('参数键值', (row) => row.value),
    dictColumn('参数类型', InfraExcelDictTypes.CONFIG_TYPE, (row) => row.type),
    dictColumn('是否可见', InfraExcelDictTypes.BOOLEAN_STRING, (row) => row.visible),
    stringColumn('备注', (row) => row.remark),
    dateTimeColumn('创建时间', (row) => row.createTime),
  ],
};

/** `GET /infra/config/export-excel`：权限 infra:config:export，Java 的 `ConfigPageReqVO` 没有 `@Valid`（pageNo=0 照常导出）。 */
export function exportConfigExcel(
  configs: Pick<ConfigService, 'getConfigPage'>,
  query: ConfigPageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(CONFIG_EXCEL, query, (q) => configs.getConfigPage(q), context);
}
