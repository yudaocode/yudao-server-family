/**
 * 代码生成 DATE 列的分页查询与请求体与 Java 基线 9be291b8 实跑逐条对照。testdata/date-query-java-probe.tsv 由
 * `output/family-six-system-infra.PUzvG2/nodejs/codegen-date-query/DateQueryProbe.java` 用 yudao-server.jar 的 Spring 6.2.19
 * MockMvc（WebConversionService、GlobalExceptionHandler）得到，每行「类别<TAB>Accept-Language（- 为不带）<TAB>输入<TAB>状态 响应体」：
 * - EQ：pageReqVO.vm 非 BETWEEN 条件的 `LocalDate birthDate`（不带注解），控制器 `@Valid` 继承 PageParam；
 * - BETWEEN：`@DateTimeFormat(pattern = FORMAT_YEAR_MONTH_DAY_HOUR_MINUTE_SECOND) LocalDate[] birthDate`；
 * - BODY：saveReqVO 的 `LocalDate birthDate` 经 `@RequestBody`（Jackson LocalDateDeserializer）。
 * 查询串按 `&`、第一个 `=` 拆分后各自 URL 解码；MockMvc 不把 `+` 解成空格（Tomcat 与 Node 都会），含 `+` 原文的行不比较。
 */
import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import { ServiceException, SystemError } from '../../common/exception/service-exception.js';
import { coerceField, decodeJsonBytes } from '../json/json-decode.js';
import { PAGE_REQ_VO_ANNOTATIONS, type ParamSource, QueryBinder, SCHEMA_THEN_DATE_TIME_FORMAT } from './request-params.js';

const rows = readFileSync(new URL('./testdata/date-query-java-probe.tsv', import.meta.url), 'utf8')
  .split('\n')
  .filter((line) => line !== '')
  .map((line) => {
    const [kind = '', locale = '', input = '', result = ''] = line.split('\t');
    return { kind, locale, input, result };
  });

function source(query: string): ParamSource {
  const pairs = query.split('&').map((part): [string, string] => {
    const at = part.indexOf('=');
    return at < 0 ? [decodeURIComponent(part), ''] : [decodeURIComponent(part.slice(0, at)), decodeURIComponent(part.slice(at + 1))];
  });
  const raw = (name: string): string[] => pairs.filter(([key]) => key === name).map(([, value]) => value);
  return { raw, all: raw, names: () => pairs.map(([key]) => key) };
}

function outcome(run: () => unknown): string {
  try {
    return `OK ${JSON.stringify(run())}`;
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

/** Java 响应体（CommonResult）对应的 Node 结果：成功取 data 的该字段，400 取文案，500 为系统异常。 */
function expected(result: string, field = 'birthDate'): string {
  const body = JSON.parse(result.slice(result.indexOf(' ') + 1)) as { code: number; msg: string; data: Record<string, unknown> | null };
  if (body.code === 0) {
    return `OK ${JSON.stringify(body.data?.[field] ?? null)}`;
  }
  return body.code === 500 ? 'SYSTEM' : `BAD ${body.msg}`;
}

/** 本地时间文本 `yyyy-MM-dd HH:mm:ss[.f]` 按 LocalDateTime#toString：秒与纳秒为零时省略秒，纳秒按 3、6、9 位输出。 */
function javaDateTimeString(value: string): string {
  const [date = '', time = ''] = value.split(' ');
  const [hms = '', fraction = ''] = time.split('.');
  const [hour, minute, second] = hms.split(':');
  const nanos = fraction.padEnd(9, '0');
  if (Number(nanos) === 0) {
    return `${date}T${hour}:${minute}${second === '00' ? '' : `:${second}`}`;
  }
  const digits = nanos.endsWith('000000') ? 3 : nanos.endsWith('000') ? 6 : 9;
  return `${date}T${hour}:${minute}:${second}.${nanos.slice(0, digits)}`;
}

function rejected(type: string, value: string): string {
  return (
    `BAD 请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type '${type}' for property 'birthDate'; ` +
    `Failed to convert from type [java.lang.String] to type [java.time.LocalDate] for value [${value}]`
  );
}

/**
 * 有意不同（nodejs/AGENTS.md 第 13 节）：Spring 默认的 LocalDate 格式化先按 SHORT 风格（随 Accept-Language）解析，Node 只实现
 * 与语言无关的 ISO 回退；年份只认 0000～9999 的四位数，Spring 的 ISO 回退还接受带符号的扩展年份。
 */
const SHORT_STYLE = new Set(['birthDate=1/2/00', 'birthDate=2000/1/2', 'birthDate=2000/01/02']);
const SIGNED_YEARS = new Map([
  ['birthDate=%2B12000-01-02', '+12000-01-02'],
  ['birthDate=-0001-01-01', '-0001-01-01'],
]);

const compared = (kind: string) => rows.filter((row) => row.kind === kind && row.locale === '-' && !row.input.includes('+'));

describe('代码生成 DATE 列与 Java MVC 实跑对照', () => {
  it('EQ：不带注解的 LocalDate，只认 yyyy-MM-dd', () => {
    const lines = compared('EQ');
    expect(lines).toHaveLength(36);
    for (const { input, result } of lines) {
      const actual = outcome(() => {
        const query = new QueryBinder(source(input));
        query.page(true);
        const birthDate = query.localDate('birthDate');
        query.done();
        return birthDate;
      });
      let want = expected(result);
      if (SHORT_STYLE.has(input)) {
        want = rejected('java.time.LocalDate', input.slice('birthDate='.length));
      } else if (SIGNED_YEARS.has(input)) {
        want = rejected('java.time.LocalDate', SIGNED_YEARS.get(input) ?? '');
      }
      expect(actual, input).toBe(want);
    }
  });

  it('EQ：Accept-Language 只影响 SHORT 风格的写法', () => {
    const plain = new Map(rows.filter((row) => row.locale === '-').map((row) => [`${row.kind}\t${row.input}`, row.result]));
    for (const row of rows.filter((r) => r.locale !== '-')) {
      if (!SHORT_STYLE.has(row.input)) {
        expect(row.result, `${row.locale} ${row.input}`).toBe(plain.get(`${row.kind}\t${row.input}`));
      }
    }
  });

  it('BETWEEN：@DateTimeFormat 的 LocalDate[]，接受 yyyy-MM-dd 与带空格的日期时间，拒绝 T', () => {
    const lines = compared('BETWEEN');
    expect(lines).toHaveLength(15);
    for (const { input, result } of lines) {
      const actual = outcome(() => {
        const query = new QueryBinder(source(input));
        const range = query.dateRange('birthDate');
        query.done();
        return range;
      });
      let want = expected(result);
      if (want.startsWith('OK ')) {
        // Java 回显绑定后的整个数组（样本不超过两项），dateRange 只取前两项、不足补 null
        const items = JSON.parse(want.slice(3)) as Array<string | null>;
        want = `OK ${JSON.stringify([items[0] ?? null, items[1] ?? null])}`;
      }
      expect(actual, input).toBe(want);
    }
  });

  /**
   * testdata/datetime-query-java-probe.tsv 由 `output/family-six-system-infra.PUzvG2/nodejs/codegen-datetime-query/DateTimeQueryProbe.java`
   * 得到（同上的 MockMvc），每行「Accept-Language<TAB>查询串<TAB>状态 响应体」，data.createTime 是 LocalDateTime#toString。
   * 有意不同同 LocalDate：SHORT 风格（不带语言头与 en-US 的 `1/2/00, 12:00 AM`）与带符号的扩展年份 Node 按类型错误拒绝。
   */
  it('EQ：不带注解的 LocalDateTime，只认 ISO 的 T 写法', () => {
    const lines = readFileSync(new URL('./testdata/datetime-query-java-probe.tsv', import.meta.url), 'utf8')
      .split('\n')
      .filter((line) => line !== '')
      .map((line) => line.split('\t') as [string, string, string]);
    expect(lines).toHaveLength(135);
    const deviations = new Map([
      ['createTime=1/2/00,%2012:00%20AM', '1/2/00, 12:00 AM'],
      ['createTime=%2B12000-01-02T00:00:00', '+12000-01-02T00:00:00'],
      ['createTime=-0001-01-01T00:00:00', '-0001-01-01T00:00:00'],
    ]);
    const plain = new Map(lines.filter(([locale]) => locale === '-').map(([, input, result]) => [input, result]));
    for (const [locale, input, result] of lines) {
      if (locale !== '-') {
        // 语言只影响 SHORT 风格的写法
        if (!deviations.has(input)) {
          expect(result, `${locale} ${input}`).toBe(plain.get(input));
        }
        continue;
      }
      const actual = outcome(() => {
        const query = new QueryBinder(source(input));
        query.page(true);
        const value = query.localDateTime('createTime');
        query.done();
        return value === null ? null : javaDateTimeString(value);
      });
      const shown = deviations.get(input);
      const want =
        shown === undefined
          ? expected(result, 'createTime')
          : `BAD 请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDateTime' for property 'createTime'; ` +
            `Failed to convert from type [java.lang.String] to type [java.time.LocalDateTime] for value [${shown}]`;
      expect(actual, input).toBe(want);
    }
  });

  // Java 9be291b8 生成 VO 的下标写法（output/astra-four/checklist/java/probe.log）。
  it.each([
    ['shipDate', 'LocalDate'],
    ['checkTime', 'LocalDateTime'],
  ] as const)('生成范围字段 %s 的元素错误按声明顺序带上两个注解', (name, type) => {
    const actual = outcome(() => {
      const query = new QueryBinder(source(`${name}[0]=bad`));
      if (type === 'LocalDate') {
        query.dateRange(name, SCHEMA_THEN_DATE_TIME_FORMAT);
      } else {
        query.timeRange(name, SCHEMA_THEN_DATE_TIME_FORMAT);
      }
      query.done();
    });
    expect(actual).toBe(
      `BAD 请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.time.${type}' for property '${name}[0]'; ` +
        'Failed to convert from type [java.lang.String] to type [@io.swagger.v3.oas.annotations.media.Schema ' +
        `@org.springframework.format.annotation.DateTimeFormat java.time.${type}] for value [bad]`,
    );
  });

  /**
   * 真实生成的 pageReqVO 每个字段带 `@Schema`（上面的探针 VO 不带注解）。Java 9be291b8 实际生成的 VO 经 MockMvc 的 400 文案，
   * 取自 output/late-review-tests.RCVclZ/a716915-nodejs-mysql/date固定Java生成VO.log、datetime固定Java生成VO.log（属性 birthDate）。
   */
  it('生成的 VO 带 @Schema：类型错误文案的目标类型写出注解全名（与 Java 实际生成 VO 的六条 400 逐字一致）', () => {
    const schema = (type: string, value: string): string =>
      `BAD 请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.time.${type}' for property 'birthDate'; ` +
      `Failed to convert from type [java.lang.String] to type [@io.swagger.v3.oas.annotations.media.Schema java.time.${type}] for value [${value}]`;
    const bind = (type: 'LocalDate' | 'LocalDateTime', input: string): string =>
      outcome(() => {
        const query = new QueryBinder(source(input));
        query.page(true);
        const value =
          type === 'LocalDate' ? query.localDate('birthDate', PAGE_REQ_VO_ANNOTATIONS) : query.localDateTime('birthDate', PAGE_REQ_VO_ANNOTATIONS);
        query.done();
        return value;
      });
    for (const value of ['2000-01-02 12:00:00', '2000-01-02T12:00:00', '2000-01']) {
      expect(bind('LocalDate', `birthDate=${encodeURIComponent(value)}`), value).toBe(schema('LocalDate', value));
    }
    for (const value of ['2000-01-02 12:00:00', '2000-01-02', '2000-01']) {
      expect(bind('LocalDateTime', `birthDate=${encodeURIComponent(value)}`), value).toBe(schema('LocalDateTime', value));
    }
    // 合法值与没有注解时不变
    expect(bind('LocalDate', 'birthDate=2000-01-02')).toBe('OK "2000-01-02"');
    expect(
      outcome(() => {
        const query = new QueryBinder(source('birthDate=2000-01'));
        query.page(true);
        query.localDate('birthDate');
        query.done();
      }),
    ).toBe(
      "BAD 请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDate' for property 'birthDate'; " +
        'Failed to convert from type [java.lang.String] to type [java.time.LocalDate] for value [2000-01]',
    );
  });

  it('请求体：LocalDateDeserializer，接受带 T 的日期时间，拒绝带空格的', () => {
    const lines = rows.filter((row) => row.kind === 'BODY' && row.locale === '-');
    expect(lines).toHaveLength(9);
    for (const { input, result } of lines) {
      const actual = outcome(() => {
        const body = decodeJsonBytes(Buffer.from(input)) as Record<string, never>;
        // 没有该字段时不赋值（DTO 字段保持 null），不经过反序列化
        return 'birthDate' in body ? (coerceField('localDate', body.birthDate, 'birthDate')?.toString() ?? null) : null;
      });
      expect(actual, input).toBe(expected(result));
    }
  });
});
