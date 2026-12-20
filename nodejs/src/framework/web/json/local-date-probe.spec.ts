/**
 * LocalDate（MySQL DATE、代码生成的 LocalDate 字段）与 Java 基线 9be291b8 实跑逐条对照。testdata/local-date-java-probe.tsv
 * 由 `output/family-six-system-infra.PUzvG2/nodejs/codegen-localdate/LocalDateProbe.java` 用 yudao-server.jar 里的
 * Jackson 2.21.4、Spring 6.2.19 得到：
 * - `SER<TAB>日期<TAB>JSON`：LocalDateSerializer（write-dates-as-timestamps）；
 * - `DESER<TAB>JSON 值<TAB>OK 结果 | ERR 异常类: 消息`：LocalDateDeserializer.INSTANCE；
 * - `QUERY<TAB>名&值[&名&值]<TAB>OK 数组 | ERR 第一个字段错误的文案`：`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDate[]`。
 * Java 的异常按 GlobalExceptionHandler 对应：InvalidFormatException 是「请求参数类型错误:值」，MismatchedInputException 是
 * 「请求参数类型错误:字段路径」，其余 JsonMappingException 是系统异常。
 */
import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import { ServiceException, SystemError } from '../../common/exception/service-exception.js';
import { LocalDate } from '../../common/util/date/local-date.js';
import { coerceField, decodeJsonBytes } from './json-decode.js';
import { type ParamSource, QueryBinder } from '../binding/request-params.js';
import { toWire } from '../wire.js';

const rows = readFileSync(new URL('./testdata/local-date-java-probe.tsv', import.meta.url), 'utf8')
  .split('\n')
  .filter((line) => line !== '')
  .map((line) => line.split('\t'));

function outcome(run: () => unknown): string {
  try {
    const value = run();
    return `OK ${value === null ? 'null' : String(value)}`;
  } catch (error) {
    if (error instanceof ServiceException) {
      return `BAD ${error.message}`;
    }
    if (error instanceof SystemError) {
      return 'SYSTEM';
    }
    throw error;
  }
}

/** Java 结果对应的 Node 结果。 */
function expectedBody(result: string, detail: string): string {
  if (result === 'OK') {
    return `OK ${detail}`;
  }
  if (detail.startsWith('InvalidFormatException')) {
    const value = /from String "(.*)": Failed/.exec(detail)?.[1];
    return `BAD 请求参数类型错误:${value}`;
  }
  if (detail.startsWith('MismatchedInputException')) {
    return 'BAD 请求参数类型错误:birthDate';
  }
  return 'SYSTEM';
}

/**
 * 有意不同（nodejs/AGENTS.md「与 Java 的差异」）：带符号的扩展年份 Java 读成 LocalDate、写库时 MySQL 报错（系统异常），Node 在绑定时
 * 按系统异常拒绝；年份不超过 9999 的照常接受（如 0000、0999）。
 */
const SIGNED_YEARS = new Set(['"+12000-01-02"', '"-0001-01-01"']);

describe('LocalDate 与 Java 实跑对照', () => {
  it('响应：LocalDateSerializer 输出 [年, 月, 日]', () => {
    const lines = rows.filter(([kind]) => kind === 'SER');
    expect(lines.length).toBeGreaterThan(0);
    for (const [, text = '', json] of lines) {
      expect(JSON.stringify(toWire({ v: LocalDate.parse(text) })), text).toBe(`{"v":${json}}`);
    }
  });

  it('请求体：LocalDateDeserializer.INSTANCE', () => {
    const lines = rows.filter(([kind]) => kind === 'DESER');
    expect(lines).toHaveLength(81);
    for (const [, body = '', result = '', detail = ''] of lines) {
      const value = (decodeJsonBytes(Buffer.from(`{"birthDate":${body}}`)) as Record<string, never>).birthDate;
      const actual = outcome(() => coerceField('localDate', value, 'birthDate'));
      const expected = SIGNED_YEARS.has(body) ? 'SYSTEM' : expectedBody(result, detail);
      expect(actual, body).toBe(expected);
    }
  });

  it('查询：@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") 的 LocalDate[]', () => {
    const lines = rows.filter(([kind]) => kind === 'QUERY');
    expect(lines).toHaveLength(12);
    for (const [, query = '', result = '', detail = ''] of lines) {
      const parts = query.split('&');
      const pairs: Array<[string, string]> = [];
      for (let i = 0; i < parts.length; i += 2) {
        pairs.push([parts[i] ?? '', parts[i + 1] ?? '']);
      }
      const raw = (name: string): string[] => pairs.filter(([key]) => key === name).map(([, value]) => value);
      const source: ParamSource = { raw, all: raw, names: () => pairs.map(([key]) => key) };
      const actual = outcome(() => {
        const binder = new QueryBinder(source);
        const range = binder.dateRange('birthDate');
        binder.done();
        return JSON.stringify(range);
      });
      let expected = `BAD 请求参数不正确:${detail}`;
      if (result === 'OK') {
        // Arrays.toString 的数组（样本都不超过两项），dateRange 只取前两项、不足补 null
        const items = detail === '[]' ? [] : detail.slice(1, -1).split(', ');
        expected = `OK ${JSON.stringify([items[0] ?? null, items[1] ?? null])}`;
      }
      expect(actual, query).toBe(expected);
    }
  });
});

describe('LocalDate', () => {
  it('ofEpochDay 同 JDK（含 EPOCH_DAY 两端），越界为 null', () => {
    const cases: Array<[number, string]> = [
      [0, '1970-01-01'],
      [-1, '1969-12-31'],
      [10958, '2000-01-02'],
      [11016, '2000-02-29'],
      [-354285, '1000-01-01'],
      [-354286, '0999-12-31'],
      [-719528, '0000-01-01'],
      [-719529, '-0001-12-31'],
      [2932896, '9999-12-31'],
      [2932897, '+10000-01-01'],
      [365241780471, '+999999999-12-31'],
      [-365243219162, '-999999999-01-01'],
    ];
    for (const [day, text] of cases) {
      expect(LocalDate.ofEpochDay(day)?.toString(), String(day)).toBe(text);
    }
    expect(LocalDate.ofEpochDay(365241780472)).toBeNull();
    expect(LocalDate.ofEpochDay(-365243219163)).toBeNull();
  });

  it('parse 只认 ISO_LOCAL_DATE（STRICT），toString 与 parse 互逆', () => {
    for (const text of ['2000-01-02', '0000-01-01', '1900-02-28', '2000-02-29', '-0001-01-01', '+12000-01-02']) {
      expect(LocalDate.parse(text)?.toString()).toBe(text);
    }
    for (const text of ['2000-1-2', '2000-02-30', '1900-02-29', '2000-13-01', '+2000-01-02', '12000-01-02', '2000-01-02 ', '0000-00-00']) {
      expect(LocalDate.parse(text), text).toBeNull();
    }
  });
});
