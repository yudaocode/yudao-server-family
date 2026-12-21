/** 示例分类导出（Demo02CategoryController#exportDemo02CategoryExcel，Demo02CategoryRespVO）。 */
import type { ExcelSheetDef, ExcelWriteContext } from '../../../framework/excel/excel-column.js';
import { dateTimeColumn, longColumn, stringColumn } from '../../../framework/excel/excel-column.js';
import { exportExcel, type ExcelDownload } from '../../../framework/excel/excel-writer.js';
import type { TenantScope } from '../../../framework/tenant/tenant-scope.js';
import type { Demo02Category, Demo02CategoryListQuery } from './demo02-category.repository.js';
import type { Demo02CategoryService } from './demo02-category.service.js';

/** `示例分类.xls`，工作表「数据」。 */
export const DEMO02_CATEGORY_EXCEL: ExcelSheetDef<Demo02Category> = {
  fileName: '示例分类.xls',
  sheetName: '数据',
  columns: [
    longColumn('编号', (row) => row.id),
    stringColumn('名字', (row) => row.name),
    longColumn('父级编号', (row) => row.parentId),
    dateTimeColumn('创建时间', (row) => row.createTime),
  ],
};

/** `GET /infra/demo02-category/export-excel`：权限 infra:demo02-category:export，`@Valid Demo02CategoryListReqVO`，列表接口本身不分页。 */
export async function exportDemo02CategoryExcel(
  categories: Pick<Demo02CategoryService, 'getDemo02CategoryList'>,
  ts: TenantScope,
  query: Demo02CategoryListQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportExcel(DEMO02_CATEGORY_EXCEL, await categories.getDemo02CategoryList(ts, query), context);
}
