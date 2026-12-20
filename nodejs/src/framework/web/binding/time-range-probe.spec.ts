/**
 * `LocalDateTime[]` 查询字段绑定与 Spring 6.2.19 实跑结果逐条对照。testdata/time-range-spring-probe.tsv 复制自
 * python/tests/framework/fixtures/time_range_spring_probe.tsv（由同目录 BinderProbe.java 用 ServletRequestDataBinder、
 * DefaultFormattingConversionService 实跑得到）：每行为「查询串<TAB>结果」，结果是 `OK [数组]`、
 * `ERR count=… field=… msg=第一个字段错误的文案` 或 `EXC 异常类: 消息`。查询串按 `&`、第一个 `=` 拆分，不做 URL 解码。
 */
import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import { ServiceException, SystemError } from '../../common/exception/service-exception.js';
import { type ParamSource, QueryBinder } from './request-params.js';

function source(query: string): ParamSource {
  const pairs = query.split('&').map((part): [string, string] => {
    const at = part.indexOf('=');
    return at < 0 ? [part, ''] : [part.slice(0, at), part.slice(at + 1)];
  });
  const raw = (name: string): string[] => pairs.filter(([key]) => key === name).map(([, value]) => value);
  return {
    raw,
    all: (name) => {
      const values = raw(name);
      return values.length > 0 ? values : raw(`${name}[]`);
    },
    names: () => pairs.map(([key]) => key),
  };
}

/** LocalDateTime#toString：秒与纳秒为零时省略秒。 */
function javaToString(value: string | null): string {
  if (value === null) {
    return 'null';
  }
  const [date, time = ''] = value.split(' ');
  const [hms = '', fraction] = time.split('.');
  const [hour, minute, second] = hms.split(':');
  return `${date}T${hour}:${minute}` + (second !== '00' || fraction !== undefined ? `:${second}` : '') + (fraction === undefined ? '' : `.${fraction}`);
}

function readRows(file: string): Array<[string, string, string | undefined]> {
  return readFileSync(new URL(`./testdata/${file}`, import.meta.url), 'utf8')
    .split('\n')
    .filter((line) => line !== '')
    .map((line): [string, string, string | undefined] => {
      const [query = '', result = '', pageNo] = line.split('\t');
      return [query, result, pageNo];
    });
}

const rows = readRows('time-range-spring-probe.tsv');

/**
 * 补充探针（阶段 8 Review A1 与 Test Agent 建议 2，output/…/nodejs/binder-probe-a1/BinderProbeExtra.java，Spring 6.2.19）：
 * 下标后缀、引号下标回显、嵌套路径、`!`/`_` 前缀、时间文本边界、下标的空白/十六进制/指数/Unicode 数字；第三列是同一请求
 * 绑定后的 pageNo。
 */
const extraRows = readRows('time-range-spring-probe-extra.tsv');

/** 有意不同：年份只认 0000～9999 的四位数（AGENTS.md 第 13 节），Spring 的 ISO 回退接受带符号的扩展年份。 */
const KNOWN_DIFFERENCES = new Map([['createTime=+12024-01-01T00:00:00', 'ERR']]);

describe('LocalDateTime[] 绑定与 Spring 实跑一致', () => {
  it('用例齐全', () => {
    expect(rows.length).toBe(60);
    expect(extraRows.length).toBe(33);
  });

  it.each([...rows, ...extraRows])('%s', (query, probed, pageNo) => {
    const want = KNOWN_DIFFERENCES.has(query) ? (KNOWN_DIFFERENCES.get(query) ?? '') : probed;
    const binder = new QueryBinder(source(query));
    const boundPageNo = binder.int('pageNo');
    if (pageNo !== undefined && !want.startsWith('EXC ')) {
      expect(`pageNo=${boundPageNo === null ? 'null' : String(boundPageNo)}`).toBe(pageNo);
    }
    if (want === 'ERR') {
      expect(() => {
        binder.timeValues('createTime');
        binder.done();
      }).toThrow(ServiceException);
      return;
    }
    if (want.startsWith('EXC ')) {
      const kind = /^EXC (?:[\w.]+\.)?(\w+): /.exec(want)?.[1] ?? '';
      expect(() => binder.timeValues('createTime')).toThrow(SystemError);
      expect(() => new QueryBinder(source(query)).timeValues('createTime')).toThrow(new RegExp(`^${kind}: `));
      return;
    }
    const values = binder.timeValues('createTime');
    if (want.startsWith('OK ')) {
      // Spring 未赋值时数组为 null（`OK null`）；timeValues 不区分未赋值与空数组，两者都不加时间条件
      expect(`OK [${values.map(javaToString).join(', ')}]`).toBe(want === 'OK null' ? 'OK []' : want);
      binder.done();
      return;
    }
    const message = /^ERR count=\d+ field=\S+ msg=(.*)$/.exec(want)?.[1];
    expect(message).toBeDefined();
    let thrown: unknown = null;
    try {
      binder.done();
    } catch (error) {
      thrown = error;
    }
    expect(thrown).toBeInstanceOf(ServiceException);
    expect((thrown as ServiceException).message).toBe(`请求参数不正确:${message}`);
  });
});

/**
 * 负数下标：BeanPropertyBindingResult 的 extractOldValueForEditor 先取旧值，负数下标在值转换之前抛 InvalidPropertyException，
 * 值不合法也照样是系统异常（Java 9be291b8 双库实跑，共用 E2E test_binding_regressions 的 test_index_parsed_by_integer_parse_int）。
 */
describe('负数下标先于值转换按系统异常', () => {
  it.each(['createTime[-1]=bad', 'createTime[-1]=2024-01-01 00:00:00', 'createTime[-01]=x'])('%s', (query) => {
    expect(() => new QueryBinder(source(query)).timeValues('createTime')).toThrow(/^InvalidPropertyException: /);
  });
});

/**
 * 阶段 9 Review R9-1、R9-5、R9-6、R9-7 的探针（output/…/nodejs/binder-probe-r9/BinderProbeR9.java，Spring 6.2.19）：
 * `!name`、`_name`、`name[]` 的相互组合与错误先后、`name[0]].x`、负数年份、`!name[0]`/`_name[0]`，以及 Boolean 字段转换失败的
 * 文案（Test Agent 跟进：回退 CustomBooleanEditor，回显原值）。每行为
 * 「查询串、OK 或 ERR fields=按顺序的字段 first=…、createTime=…、pageNo=…、readStatus=…」。
 */
const r9Rows = readFileSync(new URL('./testdata/time-range-spring-probe-r9.tsv', import.meta.url), 'utf8')
  .split('\n')
  .filter((line) => line !== '')
  .map((line) => line.split('\t'));

/** 有意不同：年份只认 0000～9999 的四位数（AGENTS.md 第 13 节），Spring 接受负数年份。 */
const R9_KNOWN_DIFFERENCES = new Set(['createTime=-0001-01-01T00:00:00', 'createTime=-0001-01-01 00:00:00']);

describe('查询对象字段的 !、_、[] 组合与 Spring 实跑一致', () => {
  it('用例齐全', () => {
    expect(r9Rows.length).toBe(32);
  });

  it.each(r9Rows)('%s', (query = '', outcome = '', createTime = '', pageNo = '', readStatus = '') => {
    const binder = new QueryBinder(source(query));
    const times = binder.timeValues('createTime');
    const boundPageNo = binder.int('pageNo');
    const boundReadStatus = binder.bool('readStatus');
    let thrown: unknown = null;
    try {
      binder.done();
    } catch (error) {
      thrown = error;
    }
    if (R9_KNOWN_DIFFERENCES.has(query)) {
      expect(outcome).toBe('OK');
      expect(thrown).toBeInstanceOf(ServiceException);
      return;
    }
    expect(`pageNo=${boundPageNo === null ? 'null' : String(boundPageNo)}`).toBe(pageNo);
    expect(`readStatus=${boundReadStatus === null ? 'null' : String(boundReadStatus)}`).toBe(readStatus);
    if (outcome === 'OK') {
      expect(thrown).toBeNull();
      // Spring 未赋值时数组为 null；timeValues 不区分未赋值与空数组
      expect(`createTime=[${times.map(javaToString).join(', ')}]`).toBe(createTime === 'createTime=null' ? 'createTime=[]' : createTime);
      return;
    }
    // 第一个字段错误的完整文案（多个字段出错时的先后由它体现）
    const firstMessage = /^ERR fields=\S+ first=(.*)$/.exec(outcome)?.[1];
    expect(firstMessage).toBeDefined();
    expect(thrown).toBeInstanceOf(ServiceException);
    expect((thrown as ServiceException).message).toBe(`请求参数不正确:${firstMessage ?? ''}`);
  });
});
