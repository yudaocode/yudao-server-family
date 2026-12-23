import { readFileSync } from 'node:fs';
import { gunzipSync } from 'node:zlib';

import { describe, expect, it } from 'vitest';

import { ZoneOffsets } from './calendar.js';
import { MAX_EXPAND_STEPS, MAX_EXPRESSION_LENGTH, YEAR_BEYOND, parseCron, validCron, type Cron } from './cron.js';
import { CronComputeError, latestUntil, nextAfter, nextTimes } from './cron-next.js';

const TESTDATA = new URL('./testdata/', import.meta.url);
/** 样本生成时（JDK 17.0.17，类加载在 2026 年）的 MAX_YEAR。 */
const PROBE_MAX_YEAR = 2126;

function probe(expression: string, start: number, zone: ZoneOffsets): string {
  let cron: Cron;
  try {
    cron = parseCron(expression, PROBE_MAX_YEAR);
  } catch {
    return 'INVALID';
  }
  const parts: string[] = [];
  let at = start;
  for (let k = 0; k < 5; k++) {
    let next: number | null;
    try {
      next = nextAfter(cron, at, zone);
    } catch (error) {
      if (error instanceof CronComputeError) {
        parts.push('EXC');
        return parts.join('\t');
      }
      throw error;
    }
    if (next === null) {
      parts.push('END');
      break;
    }
    parts.push(String(next));
    at = next;
  }
  return parts.join('\t');
}

/** 本机 ICU 时区库与 JDK 17.0.17 的 tzdata 是否一致。只检查 Africa/Casablanca：JDK 在 2026-11 为 +01。 */
function tzdataMatchesJdk(zone: string): boolean {
  return zone !== 'Africa/Casablanca' || ZoneOffsets.of(zone).offsetAt(1793487659000) === 3_600_000;
}

/** 十六进制的 UTF-8 字节按 Go `string(raw)` 的方式解码：无效字节逐个记为 U+FFFD。 */
function decodeHex(hex: string): string {
  const bytes = Buffer.from(hex, 'hex');
  let out = '';
  let i = 0;
  while (i < bytes.length) {
    const lead = bytes[i] as number;
    const size = lead < 0x80 ? 1 : lead >= 0xc2 && lead < 0xe0 ? 2 : lead >= 0xe0 && lead < 0xf0 ? 3 : lead >= 0xf0 && lead < 0xf5 ? 4 : 0;
    if (size === 1) {
      out += String.fromCharCode(lead);
      i++;
      continue;
    }
    const chunk = size > 0 ? bytes.subarray(i, i + size) : undefined;
    const text = chunk && chunk.length === size ? new TextDecoder('utf-8', { fatal: false }).decode(chunk) : '�';
    if (size === 0 || text.includes('�') || Buffer.byteLength(text) !== size) {
      out += '�';
      i++;
    } else {
      out += text;
      i += size;
    }
  }
  return out;
}

describe('Quartz CronExpression 移植', () => {
  // 逐条对照 Quartz 2.5.2 实跑的结果（与 Go 共用 testdata）：是否有效，以及从起点起连续 5 次触发。
  // 样本分组（编号首字母）：f 为原 4000 条，d 夏令时、r 字符级随机、m 毫秒起点。
  it('与 Quartz 2.5.2 的 9740 条差分样本逐条一致', () => {
    const lines = gunzipSync(readFileSync(new URL('quartz_probe.tsv.gz', TESTDATA)))
      .toString('utf8')
      .split('\n')
      .filter((line) => line !== '');
    expect(lines).toHaveLength(9740);
    const failures: string[] = [];
    let skipped = 0;
    const groupTotal = new Map<string, number>();
    const groupRun = new Map<string, number>();
    for (const line of lines) {
      const [id, zone, startText, exprHex, ...rest] = line.split('\t') as [string, string, string, string, ...string[]];
      const group = id.charAt(0);
      groupTotal.set(group, (groupTotal.get(group) ?? 0) + 1);
      if (!tzdataMatchesJdk(zone)) {
        skipped++;
        continue;
      }
      groupRun.set(group, (groupRun.get(group) ?? 0) + 1);
      const expression = decodeHex(exprHex);
      const got = probe(expression, Number(startText), ZoneOffsets.of(zone));
      const want = rest.join('\t');
      if (got !== want) {
        failures.push(`${id} ${zone} ${JSON.stringify(expression)} 起点 ${startText}：期望 ${want}，实际 ${got}`);
      }
    }
    expect(failures.slice(0, 20)).toEqual([]);
    expect(failures).toHaveLength(0);
    expect(skipped).toBeLessThanOrEqual(200);
    expect(groupRun.get('f')).toBe(4000);
    for (const group of ['r', 'm']) {
      expect(groupRun.get(group)).toBe(groupTotal.get(group));
    }
  }, 120_000);

  // 年份与日历边界的 210 条 Java oracle（35 个表达式 × 3 个起点 × 2 个时区）。
  it('与 Quartz 2.5.2 的年份边界样本逐条一致', () => {
    const lines = readFileSync(new URL('year_bound_probe.tsv', TESTDATA), 'utf8').trim().split('\n');
    expect(lines).toHaveLength(210);
    const failures: string[] = [];
    for (const line of lines) {
      const [id, zone, startText, exprHex, ...rest] = line.split('\t') as [string, string, string, string, ...string[]];
      const expression = decodeHex(exprHex);
      const begin = performance.now();
      let got: string;
      try {
        got = probe(expression, Number(startText), ZoneOffsets.of(zone));
      } catch (error) {
        got = `抛出 ${String(error)}`;
      }
      expect(performance.now() - begin, `${id} 耗时`).toBeLessThan(2000);
      if (got !== rest.join('\t')) {
        failures.push(`${id} ${zone} ${JSON.stringify(expression)}：期望 ${rest.join('\t')}，实际 ${got}`);
      }
    }
    expect(failures).toEqual([]);
  }, 60_000);

  // 没有 Java oracle：Java 展开年份时耗尽内存或数值回绕不终止，这里按迭代次数上限报表达式不正确。
  it('年份展开有界', () => {
    for (const expression of [
      '0 0 0 1 1 ? 1970-2147483647',
      '0 0 0 1 1 ? 2147483640-2147483647',
      '0 0 0 1 1 ? 3001-2147483646',
      '0 0 0 1 1 ? 0-2147483647/2',
      '0 0 0 1 1 ? 1970-2147483646/7',
      '0 0 0 1 1 ? 2147483000-2147483647/1000',
    ]) {
      const begin = performance.now();
      expect(validCron(expression), expression).toBe(false);
      expect(performance.now() - begin).toBeLessThan(1000);
    }
    const years = (n: number): string => Array.from({ length: n }, () => '1970-2999').join(',');
    const repeat = (token: string, n: number): string => Array.from({ length: n }, () => token).join(',');
    expect(validCron(`0 0 0 1 1 ? ${years(1100)}`)).toBe(false);
    expect(validCron(`${repeat('0-59', 310)} 0 0 1 1 ? ${years(1000)}`)).toBe(false);
    expect(validCron(`0 0 0 ${repeat('LW', 21)} * ? ${years(1018)}`)).toBe(false);
    const under = parseCron(`0 0 0 1 1 ? ${years(1000)}`, PROBE_MAX_YEAR);
    expect(under.years.values).toHaveLength(1030);
    expect(under.expandSteps).toBeLessThanOrEqual(MAX_EXPAND_STEPS);
    expect(parseCron(`0 0 0 ${repeat('LW', 20)} * ? ${years(1018)}`, PROBE_MAX_YEAR).expandSteps).toBe(
      MAX_EXPAND_STEPS,
    );

    const start = Date.UTC(2026, 11, 7);
    const utc = ZoneOffsets.of('UTC');
    for (const [expression, want] of [
      ['0 0 0 1 1 ? 2147483646', 'END'],
      ['0 0 0 1 1 ? 3000-3005,2147483000', 'END'],
      ['0 0 0 1 1 ? 2100,2999-3001', `${Date.UTC(2100, 0, 1)}\tEND`],
    ] as const) {
      const cron = parseCron(expression, PROBE_MAX_YEAR);
      expect(cron.years.last()).toBe(YEAR_BEYOND);
      expect(cron.years.values.every((v) => v <= YEAR_BEYOND)).toBe(true);
      expect(probe(expression, start, utc), expression).toBe(want);
    }
  }, 60_000);

  it('「L」「W」「#」的日历取值同样计入展开预算', () => {
    const steps = (expression: string): number => parseCron(expression).expandSteps;
    for (const token of ['L', 'L-3', 'LW', 'L-3W', '15W']) {
      expect(steps(`0 0 0 ${token} * ?`)).toBe(steps('0 0 0 1 * ?'));
      expect(steps(`0 0 0 ${token},${token} * ?`)).toBe(steps('0 0 0 1,1 * ?'));
    }
    for (const token of ['5L', '5#2', 'L', 'FRIL', 'MON#2']) {
      expect(steps(`0 0 0 ? * ${token}`)).toBe(steps('0 0 0 ? * 5'));
    }
  });

  it('表达式超过 64 KiB 时按不正确拒绝', () => {
    const base = '0 0 0 * * ?';
    const padded = base + ' '.repeat(MAX_EXPRESSION_LENGTH - base.length);
    expect(validCron(padded)).toBe(true);
    expect(validCron(`${padded} `)).toBe(false);
  });

  it('Quartz 的怪癖', () => {
    const shanghai = ZoneOffsets.of('Asia/Shanghai');
    const start = Date.UTC(2026, 11, 6, 2); // 上海 2026-12-06 10:00
    const cases: [string, boolean, string?][] = [
      ['0 0 12 * * ?', true, '2026-12-06 12:00:00'],
      ['0 0 12 * * ? *', true, '2026-12-06 12:00:00'],
      ['0 99 * * * ?', true, '2026-12-06 10:01:00'], // 99 被当作「*」
      ['0 0 0 ? * MON#3', true, '2026-12-21 00:00:00'],
      ['0 0 0 ? * MONFOO', true, '2026-12-07 00:00:00'], // 名称之后多余的字符被忽略
      ['0 0 0 ? * mon', true, '2026-12-07 00:00:00'],
      ['0 0 0 ? * ſun', true, '2026-12-13 00:00:00'], // Java toUpperCase：ſ 为 S
      ['0 0 0 1 1 ? 2025', true],
      ['0 0 0 ? ? ?', false],
      ['0 0 0 * * *', false],
      ['0 0 0 * *', false],
      ['0 0 0 L-31 * ?', false],
      ['0 0 0 ? * MON#6', false],
      ['0 0 0 ? * 1#３', true, '2026-12-20 00:00:00'], // Integer#parseInt 接受全角数字
      ['', false],
    ];
    const shanghaiText = (millis: number): string =>
      new Date(millis + 8 * 3_600_000).toISOString().slice(0, 19).replace('T', ' ');
    for (const [expression, valid, first] of cases) {
      expect(validCron(expression), expression).toBe(valid);
      if (valid && first) {
        const next = nextAfter(parseCron(expression), start, shanghai);
        expect(next === null ? null : shanghaiText(next), expression).toBe(first);
      }
    }
    // 「2025」年已过：有效但没有下一次触发（Quartz 调度时报「will never fire」）
    expect(nextAfter(parseCron('0 0 0 1 1 ? 2025'), start, shanghai)).toBeNull();
    // 秒字段只有逗号：解析通过（StringTokenizer 跳过空串），计算时取空集合的 first() 抛异常
    expect(() => nextAfter(parseCron(', 0 0 ? * *'), start, shanghai)).toThrow(CronComputeError);
  });

  it('nextTimes 连续计算并在没有更多触发时提前结束', () => {
    const utc = ZoneOffsets.of('UTC');
    const start = Date.UTC(2026, 11, 6, 10, 0, 3, 500);
    const times = nextTimes(parseCron('0/10 * * * * ?'), start, 3, utc);
    expect(times.map((t) => new Date(t).getUTCSeconds())).toEqual([10, 20, 30]);
    expect(times.every((t) => t % 1000 === 0)).toBe(true);
    expect(nextTimes(parseCron('0 0 0 1 1 ? 2027'), start, 5, utc)).toHaveLength(1);
  });

  it('latestUntil 与逐个往后算的结果一致，含夏令时切换', () => {
    const from = Date.UTC(2026, 9, 24, 12, 0, 0);
    for (const zone of ['Asia/Shanghai', 'Europe/Berlin']) {
      const offsets = ZoneOffsets.of(zone);
      for (const expression of ['*/7 * * * * ?', '0 */5 1-3 * * ?', '30 0 2 * * ?', '0 0 9 ? * MON', '0 0 0 1 1 ? 2099']) {
        const cron = parseCron(expression);
        for (const span of [999, 61_000, 3_600_000, 40 * 3_600_000]) {
          const now = from + span;
          let latest = from;
          for (let next = nextAfter(cron, from, offsets); next !== null && next <= now; next = nextAfter(cron, next, offsets)) {
            latest = next;
          }
          expect(latestUntil(cron, from, now, offsets), `${zone} ${expression} ${span}`).toBe(latest);
        }
      }
    }
  });

  it('夏令时：跳过的时刻当天不触发，重复的时刻取后一次', () => {
    const newYork = ZoneOffsets.of('America/New_York');
    // 2026-03-08 02:00 跳到 03:00；2026-11-01 02:00 回拨到 01:00
    const spring = nextAfter(parseCron('0 30 2 8 3 ?'), Date.UTC(2026, 2, 1), newYork);
    // setCalendarHour 把不存在的 2 点改设 3 点，之后小时不再匹配、日期后移：Quartz 跳过当年，下一次是 2027 年
    expect(spring).toBe(Date.UTC(2027, 2, 8, 7, 30)); // 02:30 EST
    const fall = nextAfter(parseCron('0 30 1 1 11 ?'), Date.UTC(2026, 9, 30), newYork);
    expect(fall).toBe(Date.UTC(2026, 10, 1, 6, 30)); // 后一次 01:30 EST
  });
});
