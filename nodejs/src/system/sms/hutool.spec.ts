import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import { ZoneClock } from '../../framework/db/zone-clock.js';
import { parseJavaJson } from '../../framework/common/util/json/json-value.js';
import { javaTrim } from '../../framework/common/util/string/string.js';
import {
  fromJavaValue,
  hashMapEntries,
  type HKind,
  hutoolDecodeParamMap,
  hutoolParseJson,
  hutoolQuote,
  type HValue,
  javaParseInstantUtc,
  javaParseInteger,
  javaSplitSpaceLen,
  type KeyValue,
  linkedMapEntries,
  SmsJavaError,
  subAfterLastSpace,
  subBeforeLastSpace,
  zoneWallClock,
} from './hutool.js';

// 期望值来自 Java 探针（Hutool 5.8.48、JDK 17、时区 Asia/Shanghai）的实测输出，与 Go javamap_test.go 的 probeData 相同；
// 每行「标签 TAB 输入 TAB 结果…」，非 ASCII 与反斜杠已转义（\\、\uXXXX、\UXXXXXXXX）。
const PROBE = readFileSync(new URL('testdata/hutool-probe.txt', import.meta.url), 'utf8');

function unescapeProbe(text: string): string {
  let out = '';
  for (let i = 0; i < text.length; i++) {
    if (text[i] !== '\\' || i + 1 >= text.length) {
      out += text[i];
      continue;
    }
    const next = text[i + 1];
    if (next === '\\') {
      out += '\\';
      i++;
      continue;
    }
    if (next === 'u' || next === 'U') {
      const width = next === 'U' ? 8 : 4;
      const digits = text.slice(i + 2, i + 2 + width);
      if (digits.length === width && /^[0-9a-fA-F]+$/.test(digits)) {
        out += String.fromCodePoint(Number.parseInt(digits, 16));
        i += 1 + width;
        continue;
      }
    }
    out += '\\';
  }
  return out;
}

function probeLines(tag: string): string[][] {
  return PROBE.split('\n')
    .map((raw) => raw.split('\t'))
    .filter((parts) => parts.length >= 2 && parts[0] === tag)
    .map((parts) => parts.slice(1).map(unescapeProbe));
}

function nullable(value: string | null | undefined): string {
  return value === null || value === undefined ? '<null>' : value;
}

function probeValue(valueText: string): HValue {
  return hutoolParseJson(`{"v":${valueText}}`, false).get('v') as HValue;
}

function exceptionText(run: () => HValue | null, write: (value: HValue) => string): string {
  try {
    const value = run();
    return value === null ? 'null' : write(value);
  } catch (error) {
    if (error instanceof SmsJavaError) {
      return `EXC ${error.javaClass}`;
    }
    throw error;
  }
}

function sameException(got: string, want: string): boolean {
  return got === want || got === want.split(':', 1)[0];
}

const SHANGHAI = new ZoneClock('Asia/Shanghai');
// 2026-12-05 12:00:00 Asia/Shanghai
const FIXED_NOW = Date.UTC(2026, 11, 5, 4, 0, 0);

describe('Java HashMap / LinkedHashMap 顺序', () => {
  it('与 Java 探针的 HashMap 遍历顺序一致', () => {
    const lines = probeLines('HASHMAP_ORDER');
    expect(lines.length).toBeGreaterThanOrEqual(10);
    for (const [keysText, want] of lines) {
      const params: KeyValue[] = (keysText as string).split(',').map((key, i) => ({ key, value: parseJavaJson(String(i)) }));
      const got = hashMapEntries(params)
        .map((entry) => `${entry.key}=${entry.value.toJavaString()},`)
        .join('');
      expect(got, keysText).toBe(want);
    }
  });

  it('LinkedHashMap 重复的键保留第一次的位置、取最后的值', () => {
    const params: KeyValue[] = [
      { key: 'a', value: parseJavaJson('1') },
      { key: 'b', value: parseJavaJson('2') },
      { key: 'a', value: parseJavaJson('3') },
    ];
    expect(linkedMapEntries(params).map((entry) => `${entry.key}=${entry.value.toJavaString()}`)).toEqual(['a=3', 'b=2']);
  });
});

describe('Hutool JSON 写出', () => {
  it('JSONUtil.toJsonStr 与 Java 探针一致', () => {
    const lines = probeLines('HUTOOL_JSON');
    expect(lines).toHaveLength(11);
    for (const [input, want] of lines) {
      let got: string;
      try {
        got = fromJavaValue(parseJavaJson(input as string)).write(true);
      } catch (error) {
        if (!(error instanceof SmsJavaError)) {
          throw error;
        }
        got = `EXC ${error.javaClass}: ${error.javaMessage}`;
      }
      expect(got, input).toBe(want);
    }
  });

  it('JSONUtil.quote 的转义边界', () => {
    const got = hutoolQuote('a/\u007f\u0080\u00a0\u00a1\u2010\u2011\u2027\u2028\u202f\u2030\u2066\u206f\u2070\x01"\\\u{1f600}');
    const want = '"a/\u007f\\u0080\\u00a0\u00a1\\u2010\u2011\u2027\\u2028\\u202f\u2030\\u2066\\u206f\u2070\\u0001\\"\\\\\u{1f600}"';
    expect(got).toBe(want);
    expect(hutoolQuote('')).toBe('""');
  });
});

describe('Hutool 取值转换', () => {
  it('getStr、getBool、getInt、getLong 与 Java 探针一致', () => {
    // Hutool 的字符串转数字另有千分位逗号、指数文本等写法，这里不支持（同 Go）
    const unsupported = new Set(['"1,234"', '"1e2"']);
    for (const [input, want] of probeLines('GETSTR')) {
      expect(nullable(probeValue(input as string).str()), `getStr(${input})`).toBe(want);
    }
    for (const [input, want] of probeLines('GETBOOL')) {
      const value = probeValue(input as string).boolean();
      expect(value === null ? '<null>' : String(value), `getBool(${input})`).toBe(want);
    }
    for (const [input, want] of probeLines('GETINT')) {
      if (unsupported.has(input as string)) {
        continue;
      }
      const value = probeValue(input as string).integer();
      expect(value === null ? '<null>' : String(value), `getInt(${input})`).toBe(want);
    }
    for (const [input, want] of probeLines('GETLONG')) {
      if (unsupported.has(input as string)) {
        continue;
      }
      const value = probeValue(input as string).long();
      expect(value === null ? '<null>' : String(value), `getLong(${input})`).toBe(want);
    }
  });

  it('getLocalDateTime 与 Java 探针一致', () => {
    const clock = zoneWallClock(SHANGHAI, () => FIXED_NOW);
    // RFC 2822 写法与公元前后的儒略历换算没有实现；HH:mm:ss 取当天，单独测（同 Go）
    const unsupported = new Set(['"Fri Dec 05 04:05:06 CST 2026"', '"0000-00-00 00:00:00"', '"04:05:06"']);
    const lines = probeLines('GETLDT');
    expect(lines.length).toBeGreaterThanOrEqual(40);
    for (const [input, want] of lines) {
      if (unsupported.has(input as string)) {
        continue;
      }
      const result = probeValue(input as string).localDateTime(clock);
      expect(result === null ? 'null' : result.toJavaString(), `getLocalDateTime(${input})`).toBe(want);
    }
    expect(probeValue('"04:05:06"').localDateTime(clock)?.toJavaString()).toBe('2026-12-05T04:05:06');
    const utc = zoneWallClock(new ZoneClock('UTC'), () => FIXED_NOW);
    expect(probeValue('1764907506000').localDateTime(utc)?.toJavaString()).toBe('2025-12-05T04:05:06');
  });

  it('数字的归类、getStr 与 toString 与 Java 探针一致', () => {
    const numbers = probeLines('NUM');
    expect(numbers).toHaveLength(25);
    const kinds: Record<string, HKind> = { Integer: 'int', Long: 'int', String: 'string', BigDecimal: 'decimal' };
    for (const [input, str, kind, written] of numbers) {
      const value = probeValue(input as string);
      expect(nullable(value.str()), `getStr(${input})`).toBe(str);
      expect(value.kind, `${input} 的类型`).toBe(kinds[kind as string]);
      expect(hutoolParseJson(`{"v":${input}}`, false).write(false), `toString(${input})`).toBe(written);
    }
    const nested = probeLines('NESTED');
    expect(nested).toHaveLength(5);
    for (const [input, want] of nested) {
      expect(nullable(hutoolParseJson(input as string, false).get('v')?.str()), input).toBe(want);
    }
    const dup = probeLines('DUP')[0] as string[];
    expect(hutoolParseJson('{"a":1,"b":2,"a":3}', false).write(false)).toBe(dup[1]);
  });

  it('parseObj、parseArray、getJSONObject、getJSONArray 与 Java 探针一致', () => {
    // Hutool 另外容忍单引号、无引号的键、尾逗号、XML 等，这里一律解析失败，不在比对范围内（同 Go）
    const lenient = new Set(["{'a':'b'}", '{a:1}', '{"a":1,}', '<a>1</a>', '<html></html>', '{"a":NaN}', '{"a":01}']);
    for (const [input, want] of probeLines('ODD_OBJ')) {
      if (lenient.has(input as string)) {
        continue;
      }
      if ((want as string).startsWith('EXC ')) {
        expect(() => hutoolParseJson(input as string, false), input).toThrow(SmsJavaError);
        continue;
      }
      expect(hutoolParseJson(input as string, false).write(false), input).toBe(want);
    }
    for (const [input, want] of probeLines('ODD_ARR')) {
      if ((want as string).startsWith('EXC ')) {
        expect(() => hutoolParseJson(input as string, true), input).toThrow(SmsJavaError);
        continue;
      }
      if (input === '[{"a":1},]') {
        // Hutool 容忍尾逗号
        expect(() => hutoolParseJson(input, true)).toThrow(SmsJavaError);
        continue;
      }
      const array = hutoolParseJson(input as string, true);
      const classes = array.items
        .map((item) => `${{ int: 'Integer', object: 'JSONObject', array: 'JSONArray' }[item.kind as string] ?? ''},`)
        .join('');
      expect(`${array.write(true)} ${classes}`, input).toBe(want);
    }
    for (const [input, want] of probeLines('GETJSONARRAY')) {
      const object = hutoolParseJson(input as string, false);
      const got = exceptionText(
        () => object.arrayOf('items'),
        (value) => value.write(true),
      );
      expect(sameException(got, want as string), `${input}：${got}`).toBe(true);
    }
    for (const [input, want] of probeLines('GETJSONOBJECT')) {
      const object = hutoolParseJson(input as string, false);
      const got = exceptionText(
        () => object.objectOf('v'),
        (value) => value.write(false),
      );
      expect(sameException(got, want as string), `${input}：${got}`).toBe(true);
    }
    for (const [input, want] of probeLines('ARRAY0')) {
      const object = hutoolParseJson(input as string, false);
      const got = exceptionText(
        () => object.arrayOf('v')?.objectAt(0) ?? null,
        (value) => value.write(false),
      );
      expect(sameException(got, want as string), `${input}：${got}`).toBe(true);
    }
  });

  it('嵌套超过 1000 层时解析失败', () => {
    expect(() => hutoolParseJson(`${'['.repeat(1001)}${']'.repeat(1001)}`, true)).toThrow(SmsJavaError);
    expect(hutoolParseJson(`${'['.repeat(1000)}${']'.repeat(1000)}`, true).kind).toBe('array');
  });
});

describe('JDK 字符串、数字与时间', () => {
  it('Integer.valueOf、Long.valueOf 与 Java 探针一致', () => {
    const check = (tag: string, bits: 32 | 64): void => {
      const lines = probeLines(tag);
      expect(lines).toHaveLength(17);
      for (const [input, want] of lines) {
        let got: string;
        try {
          got = `OK ${javaParseInteger(input, bits)}`;
        } catch (error) {
          const javaError = error as SmsJavaError;
          got = `EXC java.lang.${javaError.javaClass}: ${javaError.javaMessage}`;
        }
        expect(got, `${tag}(${input})`).toBe(want);
      }
    };
    check('INTEGER_VALUEOF', 32);
    check('LONG_VALUEOF', 64);
    for (const tag of ['INTEGER_VALUEOF_NULL', 'LONG_VALUEOF_NULL']) {
      const want = (probeLines(tag)[0] as string[])[1];
      expect(() => javaParseInteger(null, 32)).toThrow(SmsJavaError);
      try {
        javaParseInteger(null, 64);
      } catch (error) {
        const javaError = error as SmsJavaError;
        expect(`EXC java.lang.${javaError.javaClass}: ${javaError.javaMessage}`).toBe(want);
      }
    }
  });

  it('split(" ").length 与 trim 与 Java 探针一致', () => {
    for (const [input, want] of probeLines('SPLIT_TRIM')) {
      expect(String(javaSplitSpaceLen(javaTrim(input as string))), input).toBe(want);
    }
    for (const [input, want] of probeLines('SPLIT_RAW')) {
      expect(String(javaSplitSpaceLen(input as string)), input).toBe(want);
    }
  });

  it('subBefore / subAfter 最后一个空格', () => {
    const cases: Array<[string, string, string]> = [
      ['id app', 'id', 'app'],
      [' id app', ' id', 'app'],
      ['id app ', 'id app', ''],
      ['id  app', 'id ', 'app'],
      ['id', 'id', ''],
      ['', '', ''],
      [' id', '', 'id'],
    ];
    for (const [input, before, after] of cases) {
      expect(subBeforeLastSpace(input), input).toBe(before);
      expect(subAfterLastSpace(input), input).toBe(after);
    }
  });

  it('Instant.parse 与 Java 探针一致', () => {
    const lines = probeLines('INSTANT');
    expect(lines.length).toBeGreaterThanOrEqual(20);
    for (const [input, want] of lines) {
      if (input === '<null>') {
        expect(() => javaParseInstantUtc(null)).toThrow('NullPointerException: text');
        continue;
      }
      if ((want as string).startsWith('EXC ')) {
        const wantClass = (want as string).slice(4).split(':', 1)[0]?.replace('java.time.format.', '');
        try {
          javaParseInstantUtc(input);
          expect.fail(`Instant.parse(${input}) 应失败`);
        } catch (error) {
          expect((error as SmsJavaError).javaClass, input).toBe(wantClass);
        }
        continue;
      }
      expect(`OK ${javaParseInstantUtc(input).toJavaString()}`, input).toBe(want);
    }
  });
});

describe('HttpUtil.decodeParamMap', () => {
  it('与 Java 探针一致', () => {
    // 键里带 `=` 的用例与按 `=` 拆分期望值冲突，单独断言（同 Go）
    for (const [input, want] of probeLines('DECODE')) {
      if (input === 'a%3D1=2' || input === 'a=1&amp;amp;b=2') {
        continue;
      }
      const expected = new Map<string, string | null>();
      for (const pair of (want as string).split(';')) {
        if (pair === '') {
          continue;
        }
        const at = pair.indexOf('=');
        const key = pair.slice(0, at);
        const value = pair.slice(at + 1);
        expected.set(key, value === '<null>' ? null : value);
      }
      expect(hutoolDecodeParamMap(input as string), input).toEqual(expected);
    }
    expect(hutoolDecodeParamMap('a%3D1=2').get('a=1')).toBe('2');
    const amp = hutoolDecodeParamMap('a=1&amp;amp;b=2');
    expect(amp.get('a')).toBe('1');
    expect(amp.get('amp;b')).toBe('2');
  });

  it('逐个键值与 Java 探针一致', () => {
    const lines = probeLines('DECODEN');
    expect(lines.length).toBeGreaterThanOrEqual(23);
    for (const fields of lines) {
      const [input, count] = fields;
      const got = hutoolDecodeParamMap(input as string);
      expect(String(got.size), input).toBe(count);
      for (let i = 2; i + 1 < fields.length; i += 2) {
        const key = fields[i] as string;
        const value = fields[i + 1] as string;
        expect(got.has(key), `${input} 的 ${key}`).toBe(true);
        expect(nullable(got.get(key)), `${input} 的 ${key}`).toBe(value);
      }
    }
  });
});
