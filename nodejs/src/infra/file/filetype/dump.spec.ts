import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import { javaCompareStrings } from './clause.js';
import { getDefaultMimeTypes, type MimeTypes } from './mime-types.js';
import type { MimeType } from './mime-type.js';

/** 对应探针 DumpModel.esc：反斜杠与非可打印 ASCII 转成 \uXXXX（按 UTF-16 码元）。 */
function escapeDump(s: string): string {
  let out = '';
  for (let i = 0; i < s.length; i++) {
    const u = s.charCodeAt(i);
    if (u === 0x5c) out += '\\\\';
    else if (u < 0x20 || u > 0x7e) out += `\\u${u.toString(16).padStart(4, '0')}`;
    else out += s[i];
  }
  return out;
}

/** 生成与 Java 探针 DumpModel 同格式的内部模型转储，用于比对 magic 排序、root-XML、文件名模式和类型表。 */
function buildModelDump(m: MimeTypes): string {
  const lines: string[] = [];
  m.magics.forEach((mg, i) => {
    lines.push(`M\t${i}\t${mg.priority}\t${mg.size()}\t${mg.type.name()}\t${escapeDump(mg.str)}`);
  });
  m.xmls.forEach((x, i) => {
    for (const r of x.rootXml) {
      const ns = r.namespaceURI === '' ? 'null' : r.namespaceURI;
      const local = r.localName === '' ? 'null' : r.localName;
      lines.push(`X\t${i}\t${x.name()}\t${escapeDump(ns)}\t${escapeDump(local)}`);
    }
  });
  const keys = (mp: ReadonlyMap<string, MimeType>): string[] => [...mp.keys()].sort(javaCompareStrings);
  for (const k of keys(m.patterns.names)) {
    lines.push(`N\t${escapeDump(k)}\t${(m.patterns.names.get(k) as MimeType).name()}`);
  }
  for (const k of keys(m.patterns.extensions)) {
    lines.push(`E\t${escapeDump(k)}\t${(m.patterns.extensions.get(k) as MimeType).name()}`);
  }
  for (const g of m.patterns.sortedGlobs) {
    lines.push(`G\t${escapeDump(g.key)}\t${g.type.name()}`);
  }
  lines.push(`L\t${m.patterns.minExtLen}\t${m.patterns.maxExtLen}`);
  for (const k of keys(m.types)) {
    const mt = m.types.get(k) as MimeType;
    const sup = m.registry.getSupertype(mt.type);
    const aliases = [...m.registry.registry]
      .filter(([a, canonical]) => canonical.equals(mt.type) && a !== mt.type.toString())
      .map(([a]) => a)
      .sort(javaCompareStrings);
    lines.push(
      `T\t${k}\t${mt.name()}\t${mt.interpreted}\t${mt.extensions.join(',')}\t${sup === null ? 'null' : sup.toString()}\t${aliases.join(',')}`,
    );
  }
  return `${lines.join('\n')}\n`;
}

describe('tika-mimetypes.xml 内部模型', () => {
  // 转储全文约 300KB，不入库，仓库里只保存 SHA-256（与 Go 版 testdata/model.sha256 相同，由 Java 探针 DumpModel 生成）。
  it('转储的 SHA-256 与 Java 探针一致', () => {
    const dump = buildModelDump(getDefaultMimeTypes());
    const want = readFileSync(new URL('./testdata/model.sha256', import.meta.url), 'utf8').trim();
    expect(createHash('sha256').update(dump, 'utf8').digest('hex')).toBe(want);
  }, 60_000);
});
