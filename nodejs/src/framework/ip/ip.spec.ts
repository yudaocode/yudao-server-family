// testdata/java.tsv 是 Java 9be291b8 的 IPUtils#getAreaId（ip2region 2.7.0、JDK 17.0.17）对 testdata/cases.tsv 的
// 196 条输入（十六进制 UTF-8）的实跑结果，原样取自 go/internal/framework/ip/testdata。
import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import { formatArea, getArea, getAreaId, ID_CHINA, ID_GLOBAL, IpLookupError } from './ip.js';

function readTsv(name: string): string[][] {
  return readFileSync(new URL(`testdata/${name}`, import.meta.url), 'utf8')
    .split('\n')
    .filter((line) => line !== '')
    .map((line) => line.split('\t'));
}

describe('IPUtils#getAreaId（对照 Java 实跑）', () => {
  it('cases.tsv 196 条逐条一致', () => {
    const cases = readTsv('cases.tsv');
    const expected = readTsv('java.tsv');
    expect(cases).toHaveLength(196);
    expect(expected).toHaveLength(196);
    const failures: string[] = [];
    cases.forEach((row, i) => {
      const want = expected[i]!;
      expect(want[0]).toBe(row[0]);
      // 输入是 UTF-8 字节；非法 UTF-8 经 HTTP 参数解码后同样是 U+FFFD，不是数字
      const input = Buffer.from(row[1]!, 'hex').toString('utf8');
      let got: string;
      try {
        got = `OK\t${getAreaId(input)}`;
      } catch (error) {
        expect(error).toBeInstanceOf(IpLookupError);
        got = `ERR\t${(error as IpLookupError).kind}`;
      }
      if (got !== `${want[1]}\t${want[2]}`) {
        failures.push(`${row[0]} ${JSON.stringify(input)}：得到 ${got}，Java ${want[1]}\t${want[2]}`);
      }
    });
    expect(failures).toEqual([]);
  });
});

describe('AreaUtils', () => {
  it('地区树与 format', () => {
    const china = getArea(ID_CHINA);
    expect(china?.name).toBe('中国');
    expect(china?.parent?.id).toBe(ID_GLOBAL);
    expect(china?.children).toHaveLength(34);
    const first = china!.children[0]!;
    expect([first.id, first.name, first.type]).toEqual([110000, '北京市', 2]);
    expect(getArea(999999)).toBeNull();
    const cases: Array<[number, string]> = [
      [310106, '上海市 上海市 静安区'],
      [110101, '北京市 北京市 东城区'],
      [110000, '北京市'],
      [166, '美国'],
      [ID_CHINA, '中国'],
      [ID_GLOBAL, '全球'],
    ];
    for (const [id, want] of cases) {
      expect(formatArea(id), String(id)).toBe(want);
    }
    expect(formatArea(999999)).toBeNull();
    // area.csv 4046 行加「全球」
    let count = 0;
    const walk = (area: { children: readonly unknown[] }): void => {
      count++;
      area.children.forEach((child) => walk(child as { children: readonly unknown[] }));
    };
    walk(getArea(ID_GLOBAL)!);
    expect(count).toBe(4047);
  });
});
