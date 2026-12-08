import { readFileSync } from 'node:fs';
import { gunzipSync } from 'node:zlib';
import { describe, expect, it } from 'vitest';
import { formatHtml } from './jsoup.js';

/** jsoupCaseCount 是 testdata/jsoup_cases.tsv.gz 的用例总数（手选 2743 + 随机 4000 + 变异 2000），文件被截断时测试失败。 */
const jsoupCaseCount = 8743;

/**
 * 语料与期望值的生成方式（与 Go 版 go/internal/system/mail/jsoup_test.go 共用同一个 gz 文件）：
 *   - 期望值为 Jsoup 1.24.1 对 formatMailTemplateContent（参数替换之后）的实测输出；
 *   - 每行为 base64(输入) TAB base64(输出)，整体 gzip；顺序为手选、随机、变异。
 */
const casesPath = new URL('./testdata/jsoup_cases.tsv.gz', import.meta.url);

interface JsoupCase {
  input: Buffer;
  want: Buffer;
}

function loadCases(): JsoupCase[] {
  const text = gunzipSync(readFileSync(casesPath)).toString('latin1');
  const out: JsoupCase[] = [];
  for (const line of text.split('\n')) {
    if (line === '') {
      continue;
    }
    const parts = line.split('\t');
    if (parts.length !== 2) {
      throw new Error(`第 ${out.length + 1} 行格式错误`);
    }
    out.push({ input: Buffer.from(parts[0], 'base64'), want: Buffer.from(parts[1], 'base64') });
  }
  return out;
}

function abbreviateJsoupCase(s: string): string {
  const max = 600;
  const cut = s.length > max ? s.substring(0, max) + '...(截断)' : s;
  return cut.replaceAll('\n', '\\n').replaceAll('\r', '\\r').replaceAll('\0', '\\0');
}

describe('formatHtml 对照 Jsoup 1.24.1', () => {
  it('语料逐字节一致', () => {
    const cases = loadCases();
    expect(cases.length).toBe(jsoupCaseCount);
    let bad = 0;
    const reports: string[] = [];
    cases.forEach((c, idx) => {
      const got = Buffer.from(formatHtml(c.input.toString('utf8')), 'utf8');
      if (!got.equals(c.want)) {
        bad++;
        if (bad <= 5) {
          reports.push(
            `用例 ${idx + 1} 不一致\n输入: ${abbreviateJsoupCase(c.input.toString('utf8'))}\n` +
              `期望: ${abbreviateJsoupCase(c.want.toString('utf8'))}\n实际: ${abbreviateJsoupCase(got.toString('utf8'))}`,
          );
        }
      }
    });
    if (bad > 0) {
      throw new Error(`${reports.join('\n\n')}\n\n共 ${bad}/${cases.length} 个用例不一致`);
    }
  });
});

describe('formatHtml 基本行为', () => {
  it('空串原样返回', () => {
    expect(formatHtml('')).toBe('');
  });

  it('片段按 body 片段解析，只输出 body 的内部 HTML', () => {
    expect(formatHtml('<p>a<b>b</p>')).toBe('<p>a<b>b</b></p>');
    expect(formatHtml('hello &amp; <br> world')).toBe('hello &amp; <br> world');
  });

  it('整篇文档保留 html、head、body 结构', () => {
    expect(formatHtml('<html><head><title>t</title></head><body><p>x</p></body></html>')).toBe(
      '<html><head><title>t</title></head><body><p>x</p></body></html>',
    );
  });

  it('<pre> 改写为不带属性的 <div>，唯一的 <code> 子元素同时清除属性', () => {
    expect(formatHtml('<pre class=a><code class=x>hi</code></pre>')).toBe('<div><code>hi</code></div>');
    expect(formatHtml('<pre class=a>hi<code class=x>x</code></pre>')).toBe('<div>hi<code class="x">x</code></div>');
  });

  it('孤立代理项的数字引用输出为 &#x..;，成对出现则还原成补充字符', () => {
    expect(formatHtml('&#xD800;')).toBe('&#xd800;');
    expect(formatHtml('&#xD83D;&#xDE00;')).toBe('\u{1F600}');
  });
});
