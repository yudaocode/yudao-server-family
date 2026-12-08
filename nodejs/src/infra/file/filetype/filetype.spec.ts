import { readFileSync } from 'node:fs';
import { gunzipSync } from 'node:zlib';

import { describe, expect, it } from 'vitest';

import { readZip } from '../../../../test/support/zip.js';

import {
  detect,
  detectByName,
  DETECT_LIMIT,
  extension,
  isBlank,
  isImage,
  isScriptable,
  OCTET_STREAM,
} from './filetype.js';
import { extractRootElement } from './xml-root.js';

// 用例表由 Java 探针（JDK 17 + tika-core 3.3.1 + hutool-core）实跑生成，与 Go 版共用同一份 testdata：
//   - testdata/corpus.zip         合成的最小文件头语料（不含任何受版权保护的文件）
//   - testdata/detect_cases.tsv   语料 id、文件名（转义写法，`\N` 表示 null）、期望类型，对应 FileTypeUtils#getMineType(byte[], String)
//   - testdata/name_cases.tsv     仅文件名，对应 getMineType(String)
//   - testdata/ext_cases.tsv      类型串、期望扩展名（`\N` 为 Java 返回 null）、isImage、isScriptable
//   - testdata/xml_root_cases.tsv XmlRootExtractor 对小片段的根元素结果
//   - testdata/magic_samples.tsv.gz 为 849 条 magic 中的 847 条（正则 x-ms-owner、x-dbf 由语料覆盖）各合成的命中样本及变体

const TESTDATA = new URL('./testdata/', import.meta.url);

/** 还原探针的转义：`\N` 为 null，`\\` 为反斜杠，`\uXXXX` 为 UTF-16 码元（代理对按码元成对出现）。 */
function unescapeTsv(s: string): string | null {
  if (s === String.raw`\N`) return null;
  let out = '';
  for (let i = 0; i < s.length; ) {
    if (s[i] !== '\\') {
      out += s[i];
      i++;
    } else if (s[i + 1] === '\\') {
      out += '\\';
      i += 2;
    } else if (s[i + 1] === 'u' && /^[0-9a-f]{4}$/.test(s.slice(i + 2, i + 6))) {
      out += String.fromCharCode(parseInt(s.slice(i + 2, i + 6), 16));
      i += 6;
    } else {
      throw new Error(`非法转义: ${s}`);
    }
  }
  return out;
}

function readTsv(name: string): string[][] {
  const raw = readFileSync(new URL(name, TESTDATA), 'utf8');
  return raw
    .replace(/\n$/, '')
    .split('\n')
    .map((line) => line.split('\t'));
}

function loadCorpus(): Map<string, Uint8Array> {
  const files = readZip(readFileSync(new URL('corpus.zip', TESTDATA)));
  return new Map([...files].map(([name, data]) => [name.replace(/\.bin$/, ''), data]));
}

describe('filetype（对照 Java Tika 3.3.1）', () => {
  it('detect 与 Java 的 tika.detect(data[, name]) 逐条一致', () => {
    const corpus = loadCorpus();
    const rows = readTsv('detect_cases.tsv');
    const fails: string[] = [];
    for (const [id, rawName, want] of rows) {
      const data = corpus.get(id);
      if (data === undefined) throw new Error(`语料缺少 ${id}`);
      const got = detect(data, unescapeTsv(rawName));
      if (got !== want) fails.push(`detect(${id}, ${rawName}) = ${got}，Java 为 ${want}`);
    }
    expect(fails.slice(0, 40)).toEqual([]);
    expect(rows.length).toBeGreaterThan(1000);
  }, 60_000);

  it('magic 样本及变体逐条与 Java 一致', () => {
    const raw = gunzipSync(readFileSync(new URL('magic_samples.tsv.gz', TESTDATA))).toString('utf8');
    const rows = raw.replace(/\n$/, '').split('\n');
    const fails: string[] = [];
    for (const line of rows) {
      const row = line.split('\t');
      const data = new Uint8Array(Buffer.from(row[0], 'hex'));
      const got = detect(data, null);
      if (got !== row[2]) fails.push(`detect(${row[0].slice(0, 80)}) = ${got}，Java 为 ${row[2]}`);
    }
    expect(fails.slice(0, 30)).toEqual([]);
    expect(rows.length).toBeGreaterThan(1000);
  }, 60_000);

  it('detectByName 对应 getMineType(String)', () => {
    const rows = readTsv('name_cases.tsv');
    const fails: string[] = [];
    for (const row of rows) {
      const name = unescapeTsv(row[0]) as string;
      const got = detectByName(name);
      if (got !== row[1]) fails.push(`detectByName(${row[0]}) = ${got}，Java 为 ${row[1]}`);
    }
    expect(fails.slice(0, 40)).toEqual([]);
    expect(rows.length).toBeGreaterThan(100);
  });

  it('extension、isImage、isScriptable 对应 FileTypeUtils', () => {
    const rows = readTsv('ext_cases.tsv');
    const fails: string[] = [];
    for (const row of rows) {
      const mime = unescapeTsv(row[0]);
      if (mime === null) {
        // 只有 isImage / isScriptable 对 null 的返回值可比，这里没有 null 字符串
        if (row[2] !== 'false' || row[3] !== 'false') fails.push(`null 的 isImage/isScriptable 应为 false/false：${row}`);
        continue;
      }
      const wantExt = unescapeTsv(row[1]) ?? '';
      const got = extension(mime);
      if (got !== wantExt || (row[2] === 'true') !== isImage(mime) || (row[3] === 'true') !== isScriptable(mime)) {
        fails.push(`${row[0]}: extension=${got} isImage=${isImage(mime)} isScriptable=${isScriptable(mime)}，Java 为 ${wantExt} ${row[2]} ${row[3]}`);
      }
    }
    expect(fails).toEqual([]);
    expect(rows.length).toBeGreaterThan(50);
  });

  it('extractRootElement 与 Xerces 的根元素一致', () => {
    const rows = readTsv('xml_root_cases.tsv');
    const fails: string[] = [];
    for (const row of rows) {
      const src = row[1]
        .replaceAll(String.raw`\n`, '\n')
        .replaceAll(String.raw`\t`, '\t')
        .replaceAll(String.raw`\u0001`, '\x01')
        .replaceAll(String.raw`\ufeff`, "\ufeff");
      const root = extractRootElement(new Uint8Array(Buffer.from(src, 'utf8')));
      const got = root === null ? 'NULL' : `{${root.ns}}${root.local}`;
      if (got !== row[0]) fails.push(`extractRootElement(${row[1]}) = ${got}，Xerces 为 ${row[0]}`);
    }
    expect(fails).toEqual([]);
    expect(rows.length).toBeGreaterThan(30);
  });

  it('固定几条调用方关心的 Tika 行为', () => {
    const svg = Buffer.from('<svg xmlns="http://www.w3.org/2000/svg"/>');
    const bytes = (s: string): Uint8Array => new Uint8Array(Buffer.from(s));
    const cases: [string, Uint8Array, string | null, string][] = [
      ['空内容按文件名', new Uint8Array(), 'a.png', 'image/png'],
      ['空内容没有文件名', new Uint8Array(), null, OCTET_STREAM],
      ['内容是 SVG 文件名是 png，仍是 svg 的 magic', svg, 'a.png', 'image/svg+xml'],
      ['开头有空白的 SVG 不被识别为 svg', Buffer.concat([Buffer.from('\n  '), svg]), null, 'text/plain'],
      ['路径取最后一段', new Uint8Array(), 'dir/sub/a.png', 'image/png'],
      ['文件名线索只能细分已识别的类型：text/plain 不会变成 image/png', bytes('hello'), 'a.png', 'text/plain'],
      ['text/plain 可以细分为 text/csv', bytes('hello'), 'a.csv', 'text/csv'],
      ['# 之前才是 path，扩展名在 fragment 里就丢失', new Uint8Array(), 'a#b.png', OCTET_STREAM],
      ['fragment 之前的 path 才是文件名', new Uint8Array(), 'a.png#x.txt', 'image/png'],
      ['? 之后的 query 被丢弃', new Uint8Array(), 'a.png?x=.txt', 'image/png'],
      ['含空格不是合法 URI，整串当文件名', new Uint8Array(), 'a b.png', 'image/png'],
      ['%XX 按 UTF-8 解码后取最后一段', new Uint8Array(), 'a%2Fb.png', 'image/png'],
      ['非法的 % 转义不是合法 URI，整串当文件名', new Uint8Array(), 'a%zz.png', 'image/png'],
      ['scheme 不透明 URI 没有 path，文件名线索失效', new Uint8Array(), 'a:b.png', OCTET_STREAM],
    ];
    for (const [title, data, name, want] of cases) {
      expect(detect(data, name), title).toBe(want);
    }
    expect(detectByName('   \u3000')).toBe(OCTET_STREAM);
    expect(detectByName('')).toBe(OCTET_STREAM);
    expect(isScriptable('image/svg+xml')).toBe(true);
    expect(isScriptable('TEXT/HTML')).toBe(true);
    expect(isScriptable('application/xhtml+xml')).toBe(true);
    expect(isScriptable('application/vnd.openxmlformats-officedocument.wordprocessingml.document')).toBe(false);
  });

  it('isBlank 对应 hutool StrUtil.isBlank', () => {
    expect(isBlank('')).toBe(true);
    expect(isBlank(' \t\n\u3000\u2800\u200c\ufeff\u0000')).toBe(true);
    expect(isBlank(' ')).toBe(true);
    expect(isBlank(' a ')).toBe(false);
  });

  it('DETECT_LIMIT 与 Java 一致，超长内容只看头部 64KB', () => {
    expect(detect(new Uint8Array(), null)).toBe(OCTET_STREAM);
    expect(DETECT_LIMIT).toBe(256 * 1024);
    const png = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
    const big = new Uint8Array(600 * 1024).fill(0x78);
    big.set(png);
    for (const size of [png.length, 1000, DETECT_LIMIT - 1, DETECT_LIMIT, DETECT_LIMIT + 1, big.length]) {
      expect(detect(big.subarray(0, size), null)).toBe('image/png');
    }
  });
});
