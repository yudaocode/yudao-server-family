/**
 * 示例接口共用的表名、查询列、字典类型、时间换算与导出响应。
 *
 * 五张表（yudao_demo01_contact、yudao_demo02_category、yudao_demo03_student、yudao_demo03_course、yudao_demo03_grade）
 * 的 DO 都继承 BaseDO（不是 TenantBaseDO，也没有 @TenantIgnore），表带 tenant_id 列，Java 租户拦截器按列自动加条件，
 * 所以这里全部按租户隔离；PostgreSQL 的主键序列是「<表名>_seq」（`insertRow` 自动取）。
 */
import type { Response } from 'express';

import type { ExcelDownload } from '../../framework/excel/excel-writer.js';
import { type DateTimeInput, localDateTimeText } from '../../framework/web/json/json-decode.js';
import type { WallClock } from '../../framework/excel/local-date-time.js';

export const DemoTables = {
  DEMO01_CONTACT: 'yudao_demo01_contact',
  DEMO02_CATEGORY: 'yudao_demo02_category',
  DEMO03_STUDENT: 'yudao_demo03_student',
  DEMO03_COURSE: 'yudao_demo03_course',
  DEMO03_GRADE: 'yudao_demo03_grade',
} as const;

/** 性别列的字典类型（Java `@DictFormat("system_user_sex")`）。 */
export const DEMO_SEX_DICT_TYPE = 'system_user_sex';

/** 查询选择列：`alias.col AS col`，便于 getRawMany 按列名取值。 */
export function demoColumns(alias: string, columns: readonly string[]): string[] {
  return columns.map((column) => `${alias}.${column} AS ${column}`);
}

/** 请求里的 LocalDateTime 换算成写 datetime 列的本地时间文本；null 仍为 null（配合 setIfNotNull）。 */
export function localTimeOrNull(value: DateTimeInput | null, clock: WallClock): string | null {
  return value === null ? null : localDateTimeText(value, clock);
}

/** 请求体里带来的 BaseDO 审计字段（erp 子表的创建、normal 与 inner 的班级创建不调 `clean()`，MyBatis-Plus 只填充为 null 的字段）。 */
export interface SuppliedAudit {
  createTime: DateTimeInput | null;
  updateTime: DateTimeInput | null;
  creator: string | null;
  updater: string | null;
}

/**
 * DefaultDBFieldHandler#insertFill：请求里已有的值保留，为 null 才取当前时间与登录用户（匿名时 creator、updater 仍为 null，
 * 写 NULL）。
 */
export function insertAuditKeeping(now: string, operator: bigint | null, supplied: SuppliedAudit, clock: WallClock): Record<string, string | null> {
  const user = operator === null ? null : operator.toString();
  return {
    create_time: localTimeOrNull(supplied.createTime, clock) ?? now,
    update_time: localTimeOrNull(supplied.updateTime, clock) ?? now,
    creator: supplied.creator ?? user,
    updater: supplied.updater ?? user,
  };
}

/** 写出导出响应（头与内容同 ExcelUtils#write）。 */
export function writeExcelDownload(response: Response, download: ExcelDownload): void {
  response.status(200);
  for (const [name, value] of Object.entries(download.headers)) {
    response.setHeader(name, value);
  }
  response.end(download.body);
}
