import 'reflect-metadata';

import { Script } from 'node:vm';

import { describe, expect, it, vi } from 'vitest';

import { readZip } from '../../../test/support/zip.js';
import { SystemError, type ServiceException } from '../../framework/common/exception/service-exception.js';
import { decodeJsonBytes, type JsonValue } from '../../framework/web/json/json-decode.js';
import { registeredRoutes } from '../../framework/web/route.js';
import { attachmentHeaders, responseContentType } from '../file/file.controller.js';
import { buildColumns, buildTable } from './builder.js';
import { CodegenTemplateType } from '../enums/codegen-template-type.js';
import { CodegenUpdateBody, parseCodegenUpdate } from './codegen.dto.js';
import {
  type DbField,
  dbTypeOfUrl,
  EXCLUDE_TABLES,
  formatComment,
  javaTypeOf,
  MetaReader,
  mysqlJdbcType,
  sortByName,
  sqlServerJavaType,
  tableNameMatches,
} from './meta/meta.js';
import {
  removeLineContains,
  removePrefix,
  removeSuffixIgnoreCase,
  sanitizeComment,
  subAfter,
  subBefore,
  toCamelCase,
  toSymbolCase,
  toUnderlineCase,
  underlineToCamel,
} from './meta/naming.js';
import { zip } from './engine/zip.js';

import './codegen.controller.js';

describe('代码生成路由（对照 CodegenController）', () => {
  it('方法、路径与权限', () => {
    const routes = registeredRoutes()
      .filter((route) => route.path.startsWith('/admin-api/infra/codegen/'))
      .map((route) => `${route.method} ${route.path.replace('/admin-api', '')} ${(route.access.permissions ?? []).join(',')}`)
      .sort();
    expect(routes).toEqual(
      [
        'GET /infra/codegen/db/table/list infra:codegen:query',
        'POST /infra/codegen/create-list infra:codegen:create',
        'PUT /infra/codegen/update infra:codegen:update',
        'PUT /infra/codegen/sync-from-db infra:codegen:update',
        'DELETE /infra/codegen/delete infra:codegen:delete',
        'DELETE /infra/codegen/delete-list infra:codegen:delete',
        'GET /infra/codegen/table/list infra:codegen:query',
        'GET /infra/codegen/table/page infra:codegen:query',
        'GET /infra/codegen/detail infra:codegen:query',
        'GET /infra/codegen/preview infra:codegen:preview',
        'GET /infra/codegen/download infra:codegen:download',
      ].sort(),
    );
  });
});

// 期望值来自 hutool 5.8.48、MyBatis Plus 3.5.18.1 的实际结果（与 Go、Rust 侧同一组用例）
describe('命名工具（对照 hutool StrUtil、MyBatis Plus NamingStrategy）', () => {
  it.each([
    [toUnderlineCase('DictType'), 'dict_type'],
    [toUnderlineCase('Demo01Contact'), 'demo01_contact'],
    [toUnderlineCase('ABCDef'), 'ABC_def'],
    [toUnderlineCase('ABC'), 'ABC'],
    [toSymbolCase('aBC', '-'), 'a-BC'],
    [toSymbolCase('Demo03Student', '-'), 'demo03-student'],
    [toSymbolCase('studentId', '-'), 'student-id'],
    [toCamelCase('dict_type'), 'dictType'],
    [toCamelCase('demo01_contact'), 'demo01Contact'],
    [toCamelCase('Abc'), 'Abc'],
    [toCamelCase('ab__CD_'), 'abCd'],
    [subBefore('system_dict_type', '_'), 'system'],
    [subBefore('dict', '_'), 'dict'],
    [subBefore('_dict', '_'), ''],
    [subAfter('system_dict_type', '_'), 'dict_type'],
    [subAfter('dict', '_'), ''],
    [removeSuffixIgnoreCase('示例联系人表', '表'), '示例联系人'],
    [removeSuffixIgnoreCase('Users TABLE', 'table'), 'Users '],
    [removePrefix('SystemDept', 'System'), 'Dept'],
    [removePrefix('Dept', 'system'), 'Dept'],
    [sanitizeComment(`a"b'c`), 'a“b‘c'],
    [removeLineContains('a\nxb\nc\n\n', 'x'), 'a\nc'],
    [removeLineContains('\nx\nb', 'x'), '\nb'],
    [underlineToCamel('create_time'), 'createTime'],
    [underlineToCamel('USER_ID'), 'userId'],
    [underlineToCamel('userName'), 'userName'],
    [underlineToCamel('Id'), 'id'],
    [underlineToCamel('_a__b_'), 'aB'],
    [underlineToCamel('c_int_unsigned'), 'cIntUnsigned'],
    [underlineToCamel('Mixed_Case'), 'mixedCase'],
  ])('%s → %s', (got, want) => {
    expect(got).toBe(want);
  });
});

describe('表结构读取（对照 MyBatis Plus Generator、Connector/J）', () => {
  it('Java 类型、JDBC 类型与注释整理', () => {
    const cases: Array<[string, number, number, string]> = [
      ['DECIMAL', 10, 2, 'BigDecimal'],
      ['DECIMAL', 10, 0, 'Long'],
      ['DECIMAL', 5, 0, 'Integer'],
      ['DECIMAL', 4, 0, 'Short'],
      ['DECIMAL', 19, 0, 'BigDecimal'],
      ['BIT', 8, 0, 'byte[]'],
      ['BIT', 1, 0, 'Boolean'],
      ['OTHER', 0, 0, 'Object'],
      ['TIMESTAMP', 0, 0, 'LocalDateTime'],
      ['LONGVARCHAR', 0, 0, 'String'],
    ];
    for (const [jdbc, length, scale, want] of cases) {
      expect(javaTypeOf(jdbc, length, scale), `${jdbc}(${length},${scale})`).toBe(want);
    }
    expect(mysqlJdbcType('tinyint', 'tinyint(1)')).toBe('BIT');
    expect(mysqlJdbcType('tinyint', 'tinyint')).toBe('TINYINT');
    expect([formatComment('  '), formatComment('a\r\nb'), formatComment('　'), formatComment(null)]).toEqual(['', 'a\tb', '', '']);
  });

  it('SQL Server 的 Java 类型照 SqlServerTypeConvert', () => {
    const cases: Record<string, string> = {
      nvarchar: 'String',
      ntext: 'String',
      bigint: 'Long',
      tinyint: 'Integer',
      date: 'LocalDate',
      time: 'LocalTime',
      datetime2: 'LocalDateTime',
      timestamp: 'LocalDateTime',
      bit: 'Boolean',
      decimal: 'Double',
      numeric: 'Double',
      money: 'BigDecimal',
      varbinary: 'byte[]',
      image: 'byte[]',
      float: 'Float',
      real: 'Float',
      uniqueidentifier: 'String',
    };
    for (const [typeName, want] of Object.entries(cases)) {
      expect(sqlServerJavaType(typeName), typeName).toBe(want);
    }
  });

  it('JdbcUtils#getDbType 的归类', () => {
    const cases: Record<string, string> = {
      'jdbc:mysql://h/db': 'MYSQL',
      'JDBC:MYSQL://H/DB': 'MYSQL',
      'jdbc:mariadb://h': 'MARIADB',
      'jdbc:oracle:thin:@h': 'ORACLE',
      'jdbc:sqlserver2012://h': 'OTHER',
      'jdbc:sqlserver://h': 'SQL_SERVER',
      'jdbc:jtds:sqlserver://h': 'SQL_SERVER2005',
      'jdbc:postgresql://h/db': 'POSTGRE_SQL',
      'jdbc:dm8://h': 'DM',
      'jdbc:kingbase8://h': 'KINGBASE_ES',
      'jdbc:oscar://h': 'OSCAR',
      'jdbc:oceanbase://h': 'OCEAN_BASE',
      'jdbc:h2:mem:x': 'H2',
      'jdbc:highgo://h': 'POSTGRE_SQL',
      'jdbc:opengauss://h': 'POSTGRE_SQL',
      'jdbc:gaussdb://h': 'POSTGRE_SQL',
      'jdbc:greenplum://h': 'OTHER',
    };
    for (const [url, want] of Object.entries(cases)) {
      expect(dbTypeOfUrl(url), url).toBe(want);
    }
  });

  it('排除表的正则与按名排序', () => {
    const [workflow, hs, dollar] = EXCLUDE_TABLES as [string, string, string];
    const cases: Array<[string, string, boolean]> = [
      [workflow, 'act_x', true],
      [workflow, 'QRTZ_X', true],
      [workflow, 'act_', false],
      [hs, 'hs_x', true],
      [dollar, 'a$b', true],
      [dollar, 'a$', true],
      [dollar, '$a', false],
      ['probe_types', 'PROBE_TYPES', true],
      ['probe.types', 'probe_types', true],
      ['probe', 'probe_types', false],
    ];
    for (const [pattern, table, want] of cases) {
      expect(tableNameMatches(pattern, table), `${pattern} ~ ${table}`).toBe(want);
    }
    expect(sortByName([{ name: 'b' }, { name: 'B' }, { name: 'a_b' }, { name: 'a' }]).map((table) => table.name)).toEqual(['B', 'a', 'a_b', 'b']);
  });

  describe('getTable 的表名', () => {
    const reader = (...names: string[]) =>
      new MetaReader((sql) => Promise.resolve(sql.includes('information_schema.TABLES') ? names.map((name) => ({ name, comment: '表' })) : []));
    const tables = ['b_second', 'a_first', 'ACT_flow', 'c$tmp'];

    it.each([
      [null, 'a_first'],
      ['', 'a_first'],
      [',', 'ACT_flow'],
      ['zzz,b_second', 'b_second'],
      ['b_second,A_FIRST', 'a_first'],
      [',b_second,', 'b_second'],
      ['[ab]_.*', 'a_first'],
      ['zzz', null],
      ['^zzz.*$', null],
    ])('%s → %s：空名字排除系统表，逗号分成多个，分完没有名字时不过滤，都取排序后的第一张', async (name, want) => {
      expect((await reader(...tables).getTable(name))?.name ?? null).toBe(want);
    });

    // 结果取自 Generator 3.5.18.1 的 StrategyConfig#matchIncludeTable（JDK 17）
    it.each([
      ['(?i)A0_PRO.*', 'a0_probe', true],
      ['(?i)x|A0_PROBE', 'a0_probe', true],
      ['(?i:A0)_probe', 'a0_probe', true],
      ['A0_PRO.*', 'a0_probe', false],
      ['a0.probe', 'a0\nprobe', false],
      ['(?is)A0.PROBE', 'a0\nprobe', true],
    ])('开头的内联标志对整个正则生效：%j ~ %j → %s', async (pattern, table, want) => {
      expect(tableNameMatches(pattern, table)).toBe(want);
      expect((await reader(table).getTable(pattern))?.name ?? null).toBe(want ? table : null);
    });

    it('JavaScript 没有的写法（占有量词、原子组）按系统异常，不当成表不存在', async () => {
      for (const pattern of ['a0_prob++e', 'a0_(?>probe)']) {
        await expect(reader('a0_probe').getTable(pattern)).rejects.toBeInstanceOf(SystemError);
      }
    });

    it('一次导入的多个正则共用 1 秒；普通表名不占用', async () => {
      let now = 0;
      const timeouts: unknown[] = [];
      const clock = vi.spyOn(performance, 'now').mockImplementation(() => now);
      const run = vi.spyOn(Script.prototype, 'runInNewContext').mockImplementation((_context, options) => {
        timeouts.push((options as { timeout: number }).timeout);
        now += 400;
        return [];
      });
      try {
        const shared = reader(...tables);
        for (const name of ['a.*', 'a_first', 'b.*', 'c.*', 'd.*']) {
          await shared.getTable(name);
        }
      } finally {
        run.mockRestore();
        clock.mockRestore();
      }
      expect(timeouts).toEqual([1000, 600, 200, 1]);
    });

    it('不是合法正则时 Java 抛 PatternSyntaxException，按系统异常', async () => {
      await expect(reader(...tables).getTable('[')).rejects.toBeInstanceOf(SystemError);
    });

    it('回溯过多的正则超过 1 秒就打断，按系统异常，不一直占住事件循环', async () => {
      await expect(reader('a'.repeat(60)).getTable('(.*)*X')).rejects.toBeInstanceOf(SystemError);
    });
  });
});

describe('导入默认值（对照 CodegenBuilder）', () => {
  it('表', () => {
    expect(buildTable({ name: 'yudao_demo01_contact', comment: '示例"联系人"表' })).toEqual({
      tableName: 'yudao_demo01_contact',
      tableComment: '示例"联系人"表',
      moduleName: 'yudao',
      businessName: 'demo01contact',
      className: 'Demo01Contact',
      classComment: '示例“联系人“',
      templateType: CodegenTemplateType.ONE,
    });
    expect(buildTable({ name: 'single', comment: '' })).toMatchObject({ moduleName: 'single', businessName: '', className: '' });
  });

  it('字段', () => {
    const field = (name: string, propertyName: string, javaType: string, keyFlag = false): DbField => ({
      name,
      jdbcType: 'VARCHAR',
      javaType,
      propertyName,
      nullable: true,
      keyFlag,
      comment: `说明"引号'`,
    });
    const columns = buildColumns(7n, [
      field('id', 'id', 'Long', true),
      field('user_name', 'userName', 'String'),
      field('status', 'status', 'Byte'),
      field('create_time', 'createTime', 'LocalDateTime'),
      field('updater', 'updater', 'String'),
      field('is_ok', 'isOk', 'Boolean'),
      field('avatar_url', 'avatarUrl', 'String'),
      field('birth_date', 'birthDate', 'LocalDate'),
    ]);
    const ops = (index: number): boolean[] => {
      const column = columns[index]!;
      return [column.createOperation, column.updateOperation, column.listOperation, column.listOperationResult];
    };
    expect([columns[0]!.ordinalPosition, ops(0), columns[0]!.htmlType]).toEqual([1, [false, true, false, true], 'input']);
    const id = Number(columns[0]!.example);
    expect(Number.isInteger(id) && id >= 1 && id < 32767).toBe(true);
    expect([ops(1), columns[1]!.listOperationCondition]).toEqual([[true, true, true, true], 'LIKE']);
    expect([columns[2]!.javaType, columns[2]!.htmlType]).toEqual(['Integer', 'radio']);
    expect([ops(3), columns[3]!.listOperationCondition, columns[3]!.htmlType]).toEqual([[false, false, true, true], 'BETWEEN', 'datetime']);
    expect([ops(4), columns[5]!.htmlType]).toEqual([[false, false, false, false], 'radio']);
    expect(columns[6]!.example).toBe('https://www.iocoder.cn');
    expect(columns[7]).toMatchObject({ htmlType: 'datetime', listOperationCondition: 'BETWEEN', ordinalPosition: 8, columnComment: '说明“引号‘', tableId: 7n });
  });
});

const TABLE = {
  id: 1,
  scene: 1,
  tableName: 't',
  tableComment: 'c',
  moduleName: 'demo',
  businessName: 'x',
  className: 'X',
  classComment: 'c',
  author: 'a',
  templateType: 1,
  frontType: 20,
  parentMenuId: 1,
};
const COLUMN = {
  id: 2,
  tableId: 1,
  columnName: 'id',
  dataType: 'BIGINT',
  columnComment: '编号',
  nullable: false,
  primaryKey: true,
  ordinalPosition: 1,
  javaType: 'Long',
  javaField: 'id',
  createOperation: false,
  updateOperation: true,
  listOperation: false,
  listOperationCondition: '=',
  listOperationResult: true,
  htmlType: 'input',
};

function body(raw: Record<string, unknown>): CodegenUpdateBody {
  const json = decodeJsonBytes(Buffer.from(JSON.stringify(raw))) as { [key: string]: JsonValue };
  return Object.assign(new CodegenUpdateBody(), { table: json['table'] ?? null, columns: json['columns'] ?? null });
}

function outcome(raw: Record<string, unknown>): string {
  try {
    const parsed = parseCodegenUpdate(body(raw));
    return `ok ${parsed.columns.length}`;
  } catch (error) {
    if (error instanceof SystemError) {
      return 'system';
    }
    const exception = error as ServiceException;
    return `${exception.code} ${exception.message}`;
  }
}

describe('修改请求的解析与校验（对照 CodegenUpdateReqVO 的 @Valid）', () => {
  it('嵌套对象、字符串布尔与多余字段', () => {
    const parsed = parseCodegenUpdate(body({ table: { ...TABLE, extra: 1 }, columns: [{ ...COLUMN, nullable: 'true', extra: 'x' }] }));
    expect([parsed.table.id, parsed.table.parentMenuId, parsed.columns[0]!.nullable, parsed.columns[0]!.tableId]).toEqual([1n, 1n, true, 1n]);
  });

  it('错误的先后与文案', () => {
    expect(outcome({ table: TABLE, columns: [COLUMN] })).toBe('ok 1');
    expect(outcome({ columns: [] })).toBe('400 请求参数不正确:表定义不能为空');
    expect(outcome({ table: TABLE })).toBe('400 请求参数不正确:字段定义不能为空');
    expect(outcome({ table: 'abc', columns: [] })).toBe('400 请求参数类型错误:table');
    expect(outcome({ table: TABLE, columns: [COLUMN, { ...COLUMN, ordinalPosition: { x: 1 } }] })).toBe('400 请求参数类型错误:columns[1].ordinalPosition');
    expect(outcome({ table: TABLE, columns: [{ ...COLUMN, nullable: 'abc' }] })).toBe('400 请求参数类型错误:abc');
    expect(outcome({ table: { ...TABLE, parentMenuId: null }, columns: [] })).toBe(
      '400 请求参数不正确:上级菜单不能为空，请前往 [修改生成配置 -> 生成信息] 界面，设置“上级菜单”字段',
    );
    expect(outcome({ table: { ...TABLE, scene: 2, parentMenuId: null }, columns: [] })).toBe('ok 0');
    expect(outcome({ table: { ...TABLE, moduleName: 'Bad' }, columns: [] })).toBe('400 请求参数不正确:模块名只能由小写字母和数字组成，且不能以数字开头');
    expect(outcome({ table: { ...TABLE, className: 'bad' }, columns: [] })).toBe('400 请求参数不正确:类名称必须以大写字母开头，且只能由字母和数字组成');
    expect(outcome({ table: TABLE, columns: [{ ...COLUMN, htmlType: null }] })).toBe('400 请求参数不正确:显示类型不能为空');
    // null 成员：@Valid 不校验 null 元素，非 null 成员照常校验；解析保留 null，服务层按 CollectionUtils#convertList 过滤
    expect(outcome({ table: TABLE, columns: [null, { ...COLUMN, htmlType: null }] })).toBe('400 请求参数不正确:显示类型不能为空');
    expect(outcome({ table: TABLE, columns: [null, COLUMN] })).toBe('ok 2');
  });
});

describe('下载的 zip（对照 hutool ZipUtil）', () => {
  it('按顺序写入、DEFLATED、UTF-8 文件名、本地 DOS 时间', () => {
    const entries = [
      { path: 'nodejs/src/a.ts', content: Buffer.from('export const a = 1;\n') },
      { path: 'yudao-ui-admin-vue3/src/views/示例/index.vue', content: Buffer.from('<template>中文</template>') },
      { path: 'empty.txt', content: Buffer.alloc(0) },
    ];
    const archive = zip(entries, '2026-12-08 13:45:31');
    const files = readZip(archive);
    expect([...files.keys()]).toEqual(entries.map((entry) => entry.path));
    for (const entry of entries) {
      expect(Buffer.from(files.get(entry.path)!).equals(entry.content)).toBe(true);
    }
    // 第一个本地文件头：通用标志位 UTF-8、方法 8、DOS 时间与日期
    expect([archive.readUInt16LE(6), archive.readUInt16LE(8)]).toEqual([0x0800, 8]);
    expect(archive.readUInt16LE(10)).toBe((13 << 11) | (45 << 5) | 15);
    expect(archive.readUInt16LE(12)).toBe(((2026 - 1980) << 9) | (12 << 5) | 8);
    // 1980 年之前按 1980-01-01 00:00:00
    const old = zip(entries.slice(0, 1), '1970-01-01 08:00:00');
    expect([old.readUInt16LE(10), old.readUInt16LE(12)]).toEqual([0, (1 << 5) | 1]);
  });

  it('响应头按附件下载', () => {
    const headers = attachmentHeaders('codegen.zip', zip([{ path: 'a.txt', content: Buffer.from('a') }], '2026-12-08 00:00:00'));
    expect(headers['Content-Type']).toBe('application/zip');
    expect(responseContentType(headers['Content-Type'])).toBe('application/zip;charset=UTF-8');
    expect(headers['Content-Disposition']).toBe(`attachment;filename="codegen.zip";filename*=UTF-8''codegen.zip`);
  });
});
