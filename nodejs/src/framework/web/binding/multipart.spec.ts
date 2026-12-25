import { describe, expect, it } from 'vitest';

import { MULTIPART_MAX_PARTS, MULTIPART_MAX_REQUEST_BYTES, type MultipartForm, parseMultipart } from './multipart.js';

const CONTENT_TYPE = 'multipart/form-data; boundary=b';

function parse(body: string, contentLength: number | null = null, contentType = CONTENT_TYPE): MultipartForm {
  return parseMultipart(contentType, { bytes: Buffer.from(body, 'utf8'), overflow: false }, contentLength);
}

function values(form: MultipartForm, name: string): string[] {
  return form.params.filter(([key]) => key === name).map(([, value]) => value);
}

function part(headers: string, content: string): string {
  return `--b\r\n${headers}\r\n\r\n${content}\r\n`;
}

describe('parseMultipart', () => {
  it('只有合法的顶层表单部件是参数或文件，跳过的部件不计数（同 Go TestMultipartSkipsNonFormDataParts）', () => {
    let body = '';
    body += part('Content-Type: text/plain', 'no-disposition');
    body += part('Content-Disposition: attachment; name="skip"', 'attachment');
    body += part('Content-Disposition: form-data; filename="nofield.txt"', 'no-name');
    body += part(
      'Content-Disposition: form-data; name="nested"\r\nContent-Type: multipart/mixed; boundary=c',
      '--c\r\nContent-Disposition: file; filename="n.txt"\r\n\r\nnested\r\n--c--',
    );
    body += part('Content-Disposition: form-data; name=token', 'v');
    body += part('Content-Disposition: form-data; name="q', 'w');
    body += part('Content-Disposition: form-data; name="a"; filename=""', 'file');
    for (let i = 0; i < MULTIPART_MAX_PARTS - 3; i++) {
      body += part('Content-Disposition: form-data; name=f', 'x');
    }
    const form = parse(`${body}--b--\r\n`);
    expect(form.error).toBeNull();
    expect(values(form, 'token')).toEqual(['v']);
    expect(values(form, '"q')).toEqual(['w']);
    expect(values(form, 'f')).toHaveLength(MULTIPART_MAX_PARTS - 3);
    expect(new Set(form.params.map(([name]) => name)).size).toBe(3);
    expect(form.files).toHaveLength(1);
    expect(form.files[0]).toMatchObject({ field: 'a', filename: '' });
    expect(form.files[0]!.content.toString()).toBe('file');

    const over = `${body}${part('Content-Disposition: form-data; name=f', 'x')}--b--\r\n`;
    expect(parse(over).error).toBe('limit');
  });

  it('Spring ContentDisposition 不能解析时整个请求失败，超限先报（同 Go TestMultipartSpringDisposition）', () => {
    const bare = '--b\r\nContent-Disposition: form-data; name="a"; filename\r\n\r\nfile\r\n';
    const skipped = '--b\r\nContent-Disposition: attachment; name="a"; foo\r\n\r\nx\r\n';
    const field = '--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n';
    expect(parse(`${bare}${field}--b--\r\n`).error).toBe('disposition');
    const ok = parse(`${skipped}${field}--b--\r\n`);
    expect(ok.error).toBeNull();
    expect(values(ok, 'f')).toEqual(['x']);
    expect(parse(`${bare}${field.repeat(MULTIPART_MAX_PARTS)}--b--\r\n`).error).toBe('limit');
  });

  it('Content-Type 参数不合法或缺 boundary 时失败（同 Go TestMultipartContentType）', () => {
    const valid = '--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n--b--\r\n';
    const cases: Array<[string, string | null]> = [
      ['Multipart/Form-Data; boundary=b', null],
      ['multipart/form-data', 'boundary'],
      ['multipart/form-data; boundary=', 'boundary'],
      ['multipart/form-data; boundary=b; boundary=c', 'boundary'],
      ['multipart/form-data;; boundary', 'boundary'],
      ['multipart/form-data; boundary="b"', null],
      ['multipart/form-data; boundary=b;', null],
    ];
    for (const [contentType, error] of cases) {
      const form = parse(valid, null, contentType);
      expect(form.error, contentType).toBe(error);
      if (error === null) {
        expect(values(form, 'f'), contentType).toEqual(['x']);
      }
    }
  });

  it('声明的长度超过整包上限时不解析，等于上限照常（同 Go TestMultipartDeclaredLength）', () => {
    const body = '--b\r\nContent-Disposition: form-data; name="token"\r\n\r\nv\r\n--b--\r\n';
    const over = parse(body, MULTIPART_MAX_REQUEST_BYTES + 1);
    expect(over.error).toBe('limit');
    expect(over.params).toEqual([]);
    expect(values(parse(body, MULTIPART_MAX_REQUEST_BYTES), 'token')).toEqual(['v']);
    expect(parseMultipart(CONTENT_TYPE, { bytes: Buffer.alloc(0), overflow: true }, null).error).toBe('limit');
  });

  it('格式错误：畸形部件头、没有结尾分隔、没有分隔行', () => {
    expect(parse('--b\r\nContent-Disposition: form-data; name=f\r\nSECRET\r\n\r\nx\r\n--b--\r\n').error).toBe('malformed');
    expect(parse('--b\r\nContent-Disposition: form-data; name=f\r\n\r\nSECRET').error).toBe('malformed');
    expect(parse('Content-Disposition: form-data; name=f\r\n\r\nx').error).toBe('malformed');
  });

  it('前言与结语忽略，部件内容按字节保留（含与分隔相似的行、LF 换行、空内容）', () => {
    const body =
      'preamble\r\n--b\r\nContent-Disposition: form-data; name="a"; filename="x.bin"\r\n\r\n' +
      'line\r\n--bx not boundary\r\n\r\n--b\r\nContent-Disposition: form-data; name=e\r\n\r\n\r\n' +
      '--b\nContent-Disposition: form-data; name=lf\n\nv\n--b--\r\nepilogue';
    const form = parse(body);
    expect(form.error).toBeNull();
    expect(form.files[0]!.content.toString()).toBe('line\r\n--bx not boundary\r\n');
    expect(form.params).toEqual([
      ['e', ''],
      ['lf', 'v'],
    ]);
  });

  it.each([
    ['Content-Disposition: form-data; name=f', 'X-Pad: '],
    ['Content-Disposition: form-data; name=f', 'X-Pad:'],
    ['Content-Disposition: form-data; name=f', 'X-Pad:  \t '],
    ['Content-Disposition: attachment', 'X-Pad: '],
  ])('部件头按原始字节计到结尾空行，512 字节通过、513 与 514 字节超限：%j、%j', (disposition, pad) => {
    const sized = (size: number): string => {
      const start = `${disposition}\r\n${pad}`;
      return part(start + 'p'.repeat(size - start.length - 4), 'x');
    };
    expect(parse(`${sized(512)}--b--\r\n`).error).toBeNull();
    expect(parse(`${sized(513)}--b--\r\n`).error).toBe('limit');
    expect(parse(`${sized(514)}--b--\r\n`).error).toBe('limit');
    // 读部件头时就超限，先于后面缺少结尾分隔
    expect(parse(sized(513)).error).toBe('limit');
    expect(parse(sized(512)).error).toBe('malformed');
  });

  it('文本字段合计超过 2 MiB 时超限', () => {
    const big = 'x'.repeat(2 * 1024 * 1024);
    expect(parse(`${part('Content-Disposition: form-data; name=f', big)}--b--\r\n`).error).toBe('limit');
  });

  it('filename* 优先、编码字解码作为原文件名', () => {
    const form = parse(
      `${part(`Content-Disposition: form-data; name="file"; filename="a.png"; filename*=UTF-8''%E4%B8%AD.png`, 'x')}--b--\r\n`,
    );
    expect(form.files[0]!.filename).toBe('中.png');
  });
});
