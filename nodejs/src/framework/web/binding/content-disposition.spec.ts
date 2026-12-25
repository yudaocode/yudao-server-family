import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import { formDataPart, javaUtf8, springDispositionValid, springFilename } from './content-disposition.js';

function testdata(name: string): string {
  return readFileSync(new URL(`./testdata/${name}`, import.meta.url), 'utf8');
}

interface FormDataCase {
  disposition: string;
  name: string;
  filename: string;
  isFile: boolean;
  ok: boolean;
}

interface ValidCase {
  header: string;
  want: boolean;
  java: string;
}

describe('javaUtf8', () => {
  // JDK 17.0.17 `new String(bytes, UTF_8)` 的实跑结果：每条是字节与 U+FFFD 的个数
  it.each([
    [[0xe4, 0xb8], 1],
    [[0xed, 0xa0, 0x80], 1],
    [[0xed, 0xa0], 1],
    [[0xed, 0xbf], 1],
    [[0xe0, 0x80, 0x80], 3],
    [[0xf4, 0x90, 0x80, 0x80], 4],
    [[0xc0, 0x80], 2],
  ])('非法序列 %j 替换为 %i 个 U+FFFD', (bytes, count) => {
    expect(javaUtf8(Uint8Array.from([0x61, ...bytes]))).toBe('a' + '\ufffd'.repeat(count));
    expect(javaUtf8(Uint8Array.from([...bytes, 0x61]))).toBe('\ufffd'.repeat(count) + 'a');
  });

  it('合法字符与 BOM 保留', () => {
    const text = '\ufeff퟿한\ue000😀';
    expect(javaUtf8(Buffer.from(text))).toBe(text);
  });
});

describe('formDataPart', () => {
  // 同 Go TestFormDataPart（Tomcat 10.1.55 FileUploadBase#getFieldName、#getFileName）
  const cases = JSON.parse(testdata('form_data_part_cases.json')) as FormDataCase[];

  it(`${cases.length} 条用例与 Go 相同`, () => {
    expect(cases).toHaveLength(41);
    for (const item of cases) {
      const part = formDataPart(item.disposition);
      const got = part === null ? { ok: false } : { ok: true, name: part.name, filename: part.filename, isFile: part.isFile };
      const want = item.ok ? { ok: true, name: item.name, filename: item.filename, isFile: item.isFile } : { ok: false };
      expect(got, item.disposition).toEqual(want);
    }
  });
});

describe('springDispositionValid', () => {
  // 同 Go TestSpringDispositionValid（Spring 6.2.19 ContentDisposition#parse 实跑；JDK 不支持的字符集名一条按支持处理）
  const cases = JSON.parse(testdata('spring_disposition_valid_cases.json')) as ValidCase[];

  it(`${cases.length} 条用例与 Go 相同`, () => {
    expect(cases).toHaveLength(69);
    for (const item of cases) {
      expect(springDispositionValid(item.header), `${item.header}（Java ${item.java}）`).toBe(item.want);
    }
  });
});

describe('springFilename', () => {
  // output/go/spring-filename-probe 在 JDK 17.0.17、Spring 6.2.19 上的实跑：[部件头, getFilename() 或 null, 异常类名或 null]。
  // GBK 编码字是已知差异（只支持 UTF-8、ISO-8859-1、US-ASCII），保留原值
  const lines = testdata('spring_filename_probe.jsonl').split('\n').filter((line) => line !== '');

  it('54 条 Java 实跑样本一致', () => {
    expect(lines).toHaveLength(54);
    for (const line of lines) {
      const [header, want, thrown] = JSON.parse(line) as [string, string | null, string | null];
      if (thrown !== null) {
        expect(springDispositionValid(header), header).toBe(false);
        continue;
      }
      expect(springDispositionValid(header), header).toBe(true);
      const got = springFilename(header);
      if (header.includes('?GBK?')) {
        expect(got, header).toBe(header.split('filename="')[1]!.replace(/"$/, ''));
        continue;
      }
      expect(got, header).toBe(want);
    }
  });
});
