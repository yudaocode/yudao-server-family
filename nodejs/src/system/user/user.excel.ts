/**
 * 用户导出、导入模板与导入文件的读取（UserController#exportUserList、importTemplate、importExcel 的 Excel 部分；
 * UserRespVO、UserImportExcelVO）。导入的业务流程在 `user-import.service.ts`。
 */
import type { DictSession } from '../../framework/dict/dict-framework-utils.js';
import type { DataPermissionScope } from '../../framework/datapermission/data-permission.js';
import type { ExcelSheetDef, ExcelWriteContext } from '../../framework/excel/excel-column.js';
import { dateTimeColumn, dictColumn, longColumn, stringColumn } from '../../framework/excel/excel-column.js';
import { withoutPaging } from '../../framework/excel/excel-export.js';
import { readExcel, type ReadField } from '../../framework/excel/excel-reader.js';
import { type ExcelDownload, exportExcel } from '../../framework/excel/excel-writer.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { ExcelDictTypes } from '../enums/excel-dict-types.js';
import type { AdminUserService } from './admin-user.service.js';
import { userResp, type UserRespVO } from './user.dto.js';

/** UserImportExcelVO（字段顺序同 Java）：导入模板与导入文件的一行。 */
export interface UserImportExcelVO {
  username: string | null;
  nickname: string | null;
  deptId: bigint | null;
  email: string | null;
  mobile: string | null;
  sex: number | null;
  status: number | null;
}

/** `用户数据.xls`，工作表「数据」（UserRespVO 上带 `@ExcelProperty` 的字段，声明顺序）。 */
export const USER_EXCEL: ExcelSheetDef<UserRespVO> = {
  fileName: '用户数据.xls',
  sheetName: '数据',
  columns: [
    longColumn('用户编号', (row) => row.id),
    stringColumn('用户名称', (row) => row.username),
    stringColumn('用户昵称', (row) => row.nickname),
    stringColumn('部门名称', (row) => row.deptName),
    stringColumn('用户邮箱', (row) => row.email),
    stringColumn('手机号码', (row) => row.mobile),
    dictColumn('用户性别', ExcelDictTypes.USER_SEX, (row) => row.sex),
    dictColumn('帐号状态', ExcelDictTypes.COMMON_STATUS, (row) => row.status),
    stringColumn('最后登录IP', (row) => row.loginIp),
    dateTimeColumn('最后登录时间', (row) => row.loginDate),
  ],
};

/** `用户导入模板.xls`，工作表「用户列表」；表头与导入读取的表头相同（UserImportExcelVO 的 `@ExcelProperty`）。 */
export const USER_IMPORT_TEMPLATE_EXCEL: ExcelSheetDef<UserImportExcelVO> = {
  fileName: '用户导入模板.xls',
  sheetName: '用户列表',
  columns: [
    stringColumn('登录名称', (row) => row.username),
    stringColumn('用户名称', (row) => row.nickname),
    longColumn('部门编号', (row) => row.deptId),
    stringColumn('用户邮箱', (row) => row.email),
    stringColumn('手机号码', (row) => row.mobile),
    dictColumn('用户性别', ExcelDictTypes.USER_SEX, (row) => row.sex),
    dictColumn('账号状态', ExcelDictTypes.COMMON_STATUS, (row) => row.status),
  ],
};

/** UserController#importTemplate 手动创建的两行示例：性别 SexEnum.MALE(1)/FEMALE(2)，状态 ENABLE(0)/DISABLE(1)。 */
export const USER_IMPORT_TEMPLATE_ROWS: readonly UserImportExcelVO[] = [
  { username: 'yunai', deptId: 1n, email: 'yunai@iocoder.cn', mobile: '15601691300', nickname: '芋道', status: 0, sex: 1 },
  { username: 'yuanma', deptId: 2n, email: 'yuanma@iocoder.cn', mobile: '15601701300', nickname: '源码', status: 1, sex: 2 },
];

/** `GET /system/user/export-excel`：权限 system:user:export，`@Validated UserPageReqVO`；部门名称按数据权限查（同 Java deptService.getDeptMap）。 */
export async function exportUserExcel(
  users: Pick<AdminUserService, 'getUserPage' | 'deptMap'>,
  ts: TenantScope,
  ds: DataPermissionScope,
  query: Parameters<AdminUserService['getUserPage']>[2],
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  const page = await users.getUserPage(ts, ds, withoutPaging(query));
  const depts = await users.deptMap(ts, ds, page.list);
  return exportExcel(
    USER_EXCEL,
    page.list.map((user) => userResp(user, depts)),
    context,
  );
}

/** `GET /system/user/get-import-template`：只需登录（Java 没有 `@PreAuthorize`）。 */
export function exportUserImportTemplate(context: ExcelWriteContext): Promise<ExcelDownload> {
  return exportExcel(USER_IMPORT_TEMPLATE_EXCEL, USER_IMPORT_TEMPLATE_ROWS, context);
}

/** 导入时按表头读取的字段（UserImportExcelVO，性别、状态是字典列）。 */
export const USER_IMPORT_READ_FIELDS = [
  { key: 'username', head: '登录名称', type: 'string' },
  { key: 'nickname', head: '用户名称', type: 'string' },
  { key: 'deptId', head: '部门编号', type: 'long' },
  { key: 'email', head: '用户邮箱', type: 'string' },
  { key: 'mobile', head: '手机号码', type: 'string' },
  { key: 'sex', head: '用户性别', type: 'dictInteger', dictType: ExcelDictTypes.USER_SEX },
  { key: 'status', head: '账号状态', type: 'dictInteger', dictType: ExcelDictTypes.COMMON_STATUS },
] as const satisfies readonly ReadField[];

/** `ExcelUtils.read(file, UserImportExcelVO.class)`：文件内容为空时返回空列表；读取失败时抛 `ExcelReadError`（系统异常）。 */
export function readUserImportExcel(content: Buffer, dicts: DictSession): Promise<UserImportExcelVO[]> {
  return readExcel(content, USER_IMPORT_READ_FIELDS, dicts);
}
