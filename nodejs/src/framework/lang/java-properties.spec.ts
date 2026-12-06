import { readdirSync, readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import { ChmTable, javaStringHashCode, loadProperties, MalformedUnicodeError, type PropertyEntry } from './java-properties.js';

/**
 * testdata/java-properties 与 Go internal/framework/javaprops/testdata 相同：inputs 下每个文件按 Properties#load 解析后的
 * 遍历顺序与键值，和 JDK 17.0.17 实跑的 expected.tsv（output/go/redis-monitor-probe 的 PropsProbe，按 entrySet 顺序）
 * 逐条一致。输入有 Redis 7.4、6.0 的 INFO 与 INFO commandstats 原文、语法边界，以及按 spread(hash) 构造的桶冲突
 * （树化、表长不足 64 时的 tryPresize、TreeBin 拆分与退回链表、同键覆盖）。
 */
const DIR = new URL('./testdata/java-properties/', import.meta.url);

/** 还原探针的转义：`\\` 与 `\uXXXX`（UTF-16 码元）。 */
function unescape(text: string): string {
  return text.replace(/\\(\\|u([0-9a-fA-F]{4}))/g, (_, escaped: string, hex: string | undefined) =>
    hex === undefined ? escaped : String.fromCharCode(Number.parseInt(hex, 16)),
  );
}

function readExpected(): Map<string, PropertyEntry[]> {
  const result = new Map<string, PropertyEntry[]>();
  for (const line of readFileSync(new URL('expected.tsv', DIR), 'utf8').split('\n')) {
    if (line === '') {
      continue;
    }
    const [file = '', key = '', ...rest] = line.split('\t');
    const value = rest.join('\t');
    expect(key, file).not.toBe('!ORDER');
    const entry = key === '!ERROR' ? { key, value } : { key: unescape(key), value: unescape(value) };
    result.set(file, [...(result.get(file) ?? []), entry]);
  }
  return result;
}

describe('Properties#load 与 ConcurrentHashMap 遍历顺序', () => {
  it('与 JDK 17 探针逐条一致', () => {
    const expected = readExpected();
    const files = readdirSync(new URL('inputs/', DIR)).sort();
    expect([files.length, expected.size]).toEqual([28, 26]);
    for (const file of files) {
      const text = readFileSync(new URL(`inputs/${file}`, DIR), 'utf8');
      const want = expected.get(file) ?? [];
      if (want.length === 1 && want[0]?.key === '!ERROR') {
        expect(() => loadProperties(text), file).toThrow(MalformedUnicodeError);
        continue;
      }
      expect(loadProperties(text), file).toEqual(want);
    }
  });

  it('表形：初始表长、tryPresize 的跳跃、TreeBin 的插入位置', () => {
    const table = new ChmTable(8);
    expect(table.sizeCtl).toBe(16);
    table.put('a', '');
    expect([table.bins?.length, table.sizeCtl]).toEqual([16, 12]);
    // 「Aa」「BB」的 hashCode 相同：四段组合出 16 个同哈希的键
    const keys = Array.from({ length: 16 }, (_, i) =>
      [3, 2, 1, 0].map((bit) => ((i >> bit) & 1) === 0 ? 'Aa' : 'BB').join(''),
    );
    expect(new Set(keys.map(javaStringHashCode)).size).toBe(1);
    for (const key of keys.slice(0, 8)) {
      table.put(key, '');
    }
    // 同键覆盖：binCount 为 1，不扩容也不计数
    table.put(keys[0] ?? '', 'x');
    expect([table.bins?.length, table.count]).toEqual([16, 9]);
    // 第 9 个追加时 binCount 为 8，表长 16 时 tryPresize(32) 一路扩到 128
    table.put(keys[8] ?? '', '');
    expect([table.bins?.length, table.sizeCtl]).toEqual([128, 96]);
    // 表长已到 64 以上：第 10 个追加后整条转成 TreeBin（顺序不变）；之后的新键放在 first 链最前面
    table.put(keys[9] ?? '', '');
    const bin = table.bins?.find((b) => b?.nodes.some((n) => n.key === keys[0]));
    expect(bin?.tree).toBe(true);
    expect([bin?.nodes[0]?.key, bin?.nodes.at(-1)?.key]).toEqual([keys[0], keys[9]]);
    table.put(keys[10] ?? '', '');
    expect(bin?.nodes[0]?.key).toBe(keys[10]);
  });
});
