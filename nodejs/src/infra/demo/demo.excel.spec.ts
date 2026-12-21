import 'reflect-metadata';

import { describe, expect, it } from 'vitest';

import type { DictDataItem, DictDataSource } from '../../framework/dict/dict-data-source.js';
import { DictFrameworkUtils } from '../../framework/dict/dict-framework-utils.js';
import { type ExcelCell, type ExcelSheetDef, type ExcelWriteContext } from '../../framework/excel/excel-column.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { DEMO01_CONTACT_EXCEL, exportDemo01ContactExcel } from './demo01/demo01-contact.excel.js';
import type { Demo01Contact, Demo01ContactPageQuery } from './demo01/demo01-contact.repository.js';
import { DEMO02_CATEGORY_EXCEL, exportDemo02CategoryExcel } from './demo02/demo02-category.excel.js';
import type { Demo02Category, Demo02CategoryListQuery } from './demo02/demo02-category.repository.js';
import { DEMO03_STUDENT_EXCEL, exportDemo03StudentExcel } from './demo03/demo03.excel.js';
import type { Demo03Student, Demo03StudentPageQuery } from './demo03/demo03.repository.js';

const DICTS: Record<string, readonly DictDataItem[]> = {
  system_user_sex: [
    { value: '1', label: '男' },
    { value: '2', label: '女' },
  ],
};
const source: DictDataSource = { getDictDataList: (type) => Promise.resolve(DICTS[type] ?? []) };
const clock = { format: (date: Date) => date.toISOString().replace('T', ' ').replace('Z', '') };
const context = (): ExcelWriteContext => ({ dicts: new DictFrameworkUtils(source).session(), clock });
const ts = TenantScope.of(1n);
const time = new Date(Date.UTC(2024, 0, 2, 3, 4, 5));

async function cells<T>(sheet: ExcelSheetDef<T>, row: T): Promise<ExcelCell[]> {
  const ctx = context();
  return Promise.all(sheet.columns.map((column) => Promise.resolve(column.cell(row, ctx))));
}

const text = (value: string): ExcelCell => ({ kind: 'text', text: value });
const blank: ExcelCell = { kind: 'blank' };

describe('demo01 联系人导出', () => {
  const row: Demo01Contact = { id: 9007199254740993n, name: '张三', sex: 1, birthday: time, description: '简介', avatar: null, createTime: time };

  it('文件名、工作表名与表头', () => {
    expect(DEMO01_CONTACT_EXCEL.fileName).toBe('示例联系人.xls');
    expect(DEMO01_CONTACT_EXCEL.sheetName).toBe('数据');
    expect(DEMO01_CONTACT_EXCEL.columns.map((column) => column.head)).toEqual(['编号', '名字', '性别', '出生年', '简介', '头像', '创建时间']);
  });

  it('单元格：Long 写文本、性别写字典标签、空头像为空单元格', async () => {
    const result = await cells(DEMO01_CONTACT_EXCEL, row);
    expect(result[0]).toEqual(text('9007199254740993'));
    expect(result[1]).toEqual(text('张三'));
    expect(result[2]).toEqual(text('男'));
    expect(result[3]!.kind).toBe('datetime');
    expect(result[4]).toEqual(text('简介'));
    expect(result[5]).toEqual(blank);
    expect(result[6]!.kind).toBe('datetime');
  });

  it('字典里没有的性别值写空串', async () => {
    const result = await cells(DEMO01_CONTACT_EXCEL, { ...row, sex: 7 });
    expect(result[2]).toEqual(text(''));
  });

  it('导出把 pageSize 改成 -1 查全部，并返回 xls 下载', async () => {
    let seen: Demo01ContactPageQuery | undefined;
    const download = await exportDemo01ContactExcel(
      {
        getDemo01ContactPage: (_ts, q) => {
          seen = q;
          return Promise.resolve({ list: [row], total: 1n });
        },
      },
      ts,
      { page: { pageNo: 2, pageSize: 10 }, name: null, sex: null, createTime: null } as unknown as Demo01ContactPageQuery,
      context(),
    );
    expect(seen!.page.pageSize).toBe(-1);
    expect(download.headers['Content-Disposition']).toContain('attachment');
    expect(download.body.length).toBeGreaterThan(0);
  });
});

describe('demo02 分类导出', () => {
  const row: Demo02Category = { id: 3n, name: '分类', parentId: 0n, createTime: time };

  it('文件名、工作表名与表头', () => {
    expect(DEMO02_CATEGORY_EXCEL.fileName).toBe('示例分类.xls');
    expect(DEMO02_CATEGORY_EXCEL.sheetName).toBe('数据');
    expect(DEMO02_CATEGORY_EXCEL.columns.map((column) => column.head)).toEqual(['编号', '名字', '父级编号', '创建时间']);
  });

  it('单元格：父级编号 0 也写成文本', async () => {
    const result = await cells(DEMO02_CATEGORY_EXCEL, row);
    expect(result[0]).toEqual(text('3'));
    expect(result[1]).toEqual(text('分类'));
    expect(result[2]).toEqual(text('0'));
    expect(result[3]!.kind).toBe('datetime');
  });

  it('导出走列表接口（不分页）', async () => {
    let called = 0;
    const download = await exportDemo02CategoryExcel(
      {
        getDemo02CategoryList: () => {
          called += 1;
          return Promise.resolve([row]);
        },
      },
      ts,
      { name: null, parentId: null, createTime: null } as unknown as Demo02CategoryListQuery,
      context(),
    );
    expect(called).toBe(1);
    expect(download.body.length).toBeGreaterThan(0);
  });
});

describe('demo03 学生导出', () => {
  const row: Demo03Student = { id: 5n, name: '李四', sex: 2, birthday: time, description: '备注', createTime: time };

  it('文件名、工作表名与表头', () => {
    expect(DEMO03_STUDENT_EXCEL.fileName).toBe('学生.xls');
    expect(DEMO03_STUDENT_EXCEL.sheetName).toBe('数据');
    expect(DEMO03_STUDENT_EXCEL.columns.map((column) => column.head)).toEqual(['编号', '名字', '性别', '出生日期', '简介', '创建时间']);
  });

  it('单元格：性别写字典标签', async () => {
    const result = await cells(DEMO03_STUDENT_EXCEL, row);
    expect(result[0]).toEqual(text('5'));
    expect(result[1]).toEqual(text('李四'));
    expect(result[2]).toEqual(text('女'));
    expect(result[3]!.kind).toBe('datetime');
    expect(result[4]).toEqual(text('备注'));
    expect(result[5]!.kind).toBe('datetime');
  });

  it('导出把 pageSize 改成 -1 查全部', async () => {
    let seen: Demo03StudentPageQuery | undefined;
    await exportDemo03StudentExcel(
      {
        getDemo03StudentPage: (_ts, q) => {
          seen = q;
          return Promise.resolve({ list: [row], total: 1n });
        },
      },
      ts,
      { page: { pageNo: 1, pageSize: 10 }, name: null, sex: null, description: null, createTime: null } as unknown as Demo03StudentPageQuery,
      context(),
    );
    expect(seen!.page).toEqual({ pageNo: 1, pageSize: -1 });
  });
});
