/**
 * 导出接口的共同写法：分页参数改成 `PAGE_SIZE_NONE`（Java 控制器的 `exportReqVO.setPageSize(PageParam.PAGE_SIZE_NONE)`），
 * 用已有 service 的分页方法查出全部，再按列定义写出。
 */
import type { PageParam } from '../common/pojo/page-param.js';
import { PAGE_SIZE_NONE } from '../common/pojo/page-param.js';
import type { PageResult } from '../common/pojo/page-result.js';
import type { ExcelSheetDef, ExcelWriteContext } from './excel-column.js';
import { type ExcelDownload, type ExcelWriteOptions, exportExcel } from './excel-writer.js';

/** `setPageSize(PAGE_SIZE_NONE)`：不改请求对象，返回 pageSize 为 -1 的副本（pageNo 保持请求值）。 */
export function withoutPaging<Q extends { readonly page: PageParam }>(query: Q): Q {
  return { ...query, page: { pageNo: query.page.pageNo, pageSize: PAGE_SIZE_NONE } };
}

/** 查全部（不分页）并导出。 */
export async function exportPageExcel<Q extends { readonly page: PageParam }, T>(
  sheet: ExcelSheetDef<T>,
  query: Q,
  load: (query: Q) => Promise<PageResult<T>>,
  context: ExcelWriteContext,
  options?: ExcelWriteOptions,
): Promise<ExcelDownload> {
  const page = await load(withoutPaging(query));
  return exportExcel(sheet, page.list, context, options);
}
