/** 岗位导出（PostController#export，PostRespVO）。 */
import type { ExcelSheetDef, ExcelWriteContext } from '../../framework/excel/excel-column.js';
import { dictColumn, integerColumn, longColumn, stringColumn } from '../../framework/excel/excel-column.js';
import { exportPageExcel } from '../../framework/excel/excel-export.js';
import type { ExcelDownload } from '../../framework/excel/excel-writer.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { ExcelDictTypes } from '../enums/excel-dict-types.js';
import type { Post, PostPageQuery } from './post.repository.js';
import type { PostService } from './post.service.js';

/** `岗位数据.xls`，工作表「岗位列表」。 */
export const POST_EXCEL: ExcelSheetDef<Post> = {
  fileName: '岗位数据.xls',
  sheetName: '岗位列表',
  columns: [
    longColumn('岗位序号', (row) => row.id),
    stringColumn('岗位名称', (row) => row.name),
    stringColumn('岗位编码', (row) => row.code),
    integerColumn('岗位排序', (row) => row.sort),
    dictColumn('状态', ExcelDictTypes.COMMON_STATUS, (row) => row.status),
  ],
};

/** `GET /system/post/export-excel`：权限 system:post:export，`@Validated PostPageReqVO`。 */
export function exportPostExcel(
  posts: Pick<PostService, 'getPostPage'>,
  ts: TenantScope,
  query: PostPageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(POST_EXCEL, query, (q) => posts.getPostPage(ts, q), context);
}
