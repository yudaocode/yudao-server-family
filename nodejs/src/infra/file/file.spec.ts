// 文件模块的纯函数对照 Java 实跑的期望（testdata 原样取自 go/internal/infra/file/testdata）：
//   - java_probe.jsonl：FileProbe.java 在 JDK 17.0.17、hutool 5.8.48、Spring 6.2.19、Jackson 2.21.4 上的实跑，每行
//     [kind, input, Java 结果]，被测逻辑逐字取自 yudao 9be291b8；
//   - config_number_probe.tsv：文件配置的字符串字段收到 JSON 数字（Jackson 读成 Map 再写回，hutool JSONUtil.toBean）；
//   - upload_probe.tsv.gz：UploadProbe.java（tika-core 3.3.1）对 filetype/testdata/corpus.zip 的 377 份语料各配 59 个
//     文件名的实跑：上传时识别的类型、validateContentType 是否放行、appendExtension 后的文件名，以及 writeAttachment
//     选定的 Content-Type、inline/attachment 与是否加 CSP sandbox。
import { mkdtempSync, mkdirSync, readFileSync, rmSync, symlinkSync, writeFileSync, readdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { gunzipSync } from 'node:zlib';

import { afterEach, describe, expect, it } from 'vitest';

import { readZip } from '../../../test/support/zip.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { ServiceException } from '../../framework/common/exception/service-exception.js';
import { parseJavaJson } from '../../framework/common/util/json/json-value.js';
import { ErrorCodes } from '../enums/error-code.js';
import { ConfigConvertError, convertClientConfig, convertString, parseClientConfig, parseStoredConfig } from './client/client-config.js';
import { LocalFileClient } from './client/local-file-client.js';
import { attachmentHeaders, contentDisposition, fallbackFilename } from './file.controller.js';
import { appendExtension, generateUploadPath, validateContentType } from './file.service.js';
import { extName, getName, isDirectoryValid, validateFileName, validatePath } from './file-path.js';
import { decodeUrlPath, encodeUrlPath, encodeUrlPathSegment, rebuildPath, removeUrlQuery } from './file-url.js';
import { DETECT_LIMIT, detect } from './filetype/filetype.js';

const TESTDATA = new URL('testdata/', import.meta.url);

function valid(check: () => unknown): string {
  try {
    return check() === false ? 'INVALID' : 'OK';
  } catch {
    return 'INVALID';
  }
}

function javaError(error: unknown): string {
  if (error instanceof ConfigConvertError) {
    return `ERR ${error.kind}`;
  }
  return 'ERR IllegalArgumentException';
}

function probe(kind: string, input: string): string {
  switch (kind) {
    case 'extName':
      return extName(input);
    case 'getName':
      return getName(input);
    case 'validFileName':
      return valid(() => validateFileName(input));
    case 'validPath':
      return valid(() => validatePath(input));
    case 'validDir':
      return valid(() => isDirectoryValid(input));
    case 'encodeSegment':
      return encodeUrlPathSegment(input);
    case 'encodePath':
      return encodeUrlPath(input);
    case 'decodePath':
      try {
        return decodeUrlPath(input);
      } catch {
        return 'ERR IllegalArgumentException';
      }
    case 'removeQuery': {
      let got: string;
      try {
        got = removeUrlQuery(input);
      } catch (error) {
        return `ERR ${(error as Error).message}`;
      }
      // 相对地址拼进程的工作目录：期望值里探针的工作目录换成了 {workdir}
      const prefix = `file:${rebuildPath(process.cwd().split('\\').join('/'))}/`;
      return got.startsWith(prefix) ? `file:{workdir}/${got.slice(prefix.length)}` : got;
    }
    case 'fallback':
      return fallbackFilename(input);
    case 'subAfterGet': {
      const index = input.indexOf('/get/');
      return index < 0 ? '' : input.slice(index + '/get/'.length);
    }
    case 'parseDb':
      try {
        return parseStoredConfig(input).toJson();
      } catch (error) {
        return javaError(error);
      }
  }
  if (kind.startsWith('toBean:')) {
    try {
      return convertClientConfig(Number(kind.slice('toBean:'.length)), parseJavaJson(input)).toJson();
    } catch (error) {
      return javaError(error);
    }
  }
  throw new Error(`未知的用例类型 ${kind}`);
}

describe('文件路径、URL 与配置（对照 Java 探针）', () => {
  it('java_probe.jsonl 452 条逐条一致', () => {
    const lines = readFileSync(new URL('java_probe.jsonl', TESTDATA), 'utf8').split('\n').filter((line) => line !== '');
    expect(lines).toHaveLength(452);
    const failures: string[] = [];
    for (const line of lines) {
      const [kind, input, want] = JSON.parse(line) as [string, string, string];
      const got = probe(kind, input);
      if (got !== want) {
        failures.push(`${kind}(${JSON.stringify(input)}) = ${JSON.stringify(got)}，Java ${JSON.stringify(want)}`);
      }
    }
    expect(failures).toEqual([]);
  });

  it('字符串字段收到 JSON 数字（config_number_probe.tsv 39 条）', () => {
    const lines = readFileSync(new URL('config_number_probe.tsv', TESTDATA), 'utf8').split('\n').filter((line) => line !== '');
    expect(lines).toHaveLength(39);
    for (const line of lines) {
      const [input, want] = line.split('\t') as [string, string];
      expect(convertString(parseJavaJson(input)), input).toBe(want);
    }
  });

  // 期望取自 hutool 5.8.48、JDK 17 的实跑
  it.each([
    ['http://a.com/x#f?y', 'http://a.com/x'],
    [' \thttp://a.com/a.png?x=1\n', 'http://a.com/a.png'],
    ['http://a.com:/x?y', 'http://a.com/x'],
    ['http://a.com:+80/x?y', 'http://a.com:80/x'],
    ['http://u@p@a.com/x?y', 'http:/x'],
    ['http://a b.com/x?y', 'http://a b.com/x'],
    ['http://a.com/中%E6%96%87.png?x=1', 'http://a.com/%E4%B8%AD%E6%96%87.png'],
    // 控制字符与不完整的 `%` 编码后保留
    ['http://a.com/a\x01.png?x=1', 'http://a.com/a%01.png'],
    ['http://a.com/a%zz?z', 'http://a.com/a%25zz'],
    // 解析不了的当作本地文件路径
    ['a.png?x=1', 'file:/work%20dir/a.png%3Fx=1'],
    ['../a//b?x', 'file:/work%20dir/../a/b%3Fx'],
    ['s3://bucket/a.png?x=1', 'file:/work%20dir/s3:/bucket/a.png%3Fx=1'],
    ['http://a.com:x/y?z', 'file:/work%20dir/http:/a.com:x/y%3Fz'],
    ['http://a\x01b.com/y?z', 'file:/work%20dir/http:/a%01b.com/y%3Fz'],
    // 开头的 `/` 之后的零宽字符被 hutool 去掉，编码过的空格保留
    ['/\ufeffa?x', 'file:/a%3Fx'],
    ['/ a?x', 'file:/%20a%3Fx'],
  ])('removeUrlQuery(%j)', (raw, want) => {
    expect(removeUrlQuery(raw, '/work dir')).toBe(want);
  });

  it('URL 与配置数字无法解析时只返回固定分类，不带原值', () => {
    expect(() => removeUrlQuery('classpath:a.png?sig=secret-sig')).toThrow(/^文件 URL 无法解析$/);
    expect(() => removeUrlQuery('https://[::1/a.png?sig=secret-sig')).toThrow(/^文件 URL 无法解析$/);
    const error = (() => {
      try {
        convertClientConfig(11, parseJavaJson('{"port":"secret.1x"}'));
      } catch (caught) {
        return caught as Error;
      }
      return null;
    })();
    expect(error).toBeInstanceOf(ConfigConvertError);
    expect(error!.message).not.toContain('secret');
  });

  it('各配置类的校验文案（多条违规时按字段声明顺序取第一条）', () => {
    const cases: Array<[number, string, string]> = [
      [1, '{}', 'domain 不能为空'],
      [1, '{"domain":""}', 'domain 不能为空'],
      [1, '{"domain":"127.0.0.1:48080"}', 'domain 必须是 URL 格式'],
      [1, '{"domain":"http://127.0.0.1:48080"}', ''],
      [10, '{"domain":"http://a"}', '基础路径不能为空'],
      [10, '{"basePath":"/tmp","domain":"http://a"}', ''],
      [11, '{"basePath":"/","domain":"http://a","host":"h","username":"u","password":"p","mode":"Passive"}', 'port 不能为空'],
      [11, '{"basePath":"/","domain":"http://a","host":"h","port":21,"username":"u","password":"p"}', '连接模式不能为空'],
      [12, '{"basePath":"/","domain":"http://a","host":"h","port":22,"username":"u"}', '密码不能为空'],
      [12, '{"basePath":"/","domain":"http://a","host":"","port":22,"username":"u","password":"p"}', 'host 不能为空'],
      [20, '{"bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":false,"enablePublicAccess":true}', 'endpoint 不能为空'],
      [20, '{"endpoint":"","bucket":"","accessKey":"","accessSecret":"","enablePathStyleAccess":false,"enablePublicAccess":true}', ''],
      [20, '{"endpoint":"e","bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":false}', '是否公开访问不能为空'],
      [
        20,
        '{"endpoint":"s3.qiniucs.com","bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":false,"enablePublicAccess":true}',
        'domain 不能为空',
      ],
      [
        20,
        '{"endpoint":"e","domain":"x","bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":false,"enablePublicAccess":true}',
        'domain 必须是 URL 格式',
      ],
    ];
    for (const [storage, text, want] of cases) {
      let got = '';
      try {
        parseClientConfig(storage, parseJavaJson(text));
      } catch (error) {
        expect(error, text).toBeInstanceOf(ServiceException);
        got = (error as ServiceException).message.replace(/^请求参数不正确:/, '');
      }
      expect(got, `${storage} ${text}`).toBe(want);
    }
    expect(() => parseClientConfig(2, parseJavaJson('{}'))).toThrow('未知的文件存储器');
  });

  it('配置按 Jackson 输出：@class 在前、字段按声明顺序、未知键忽略', () => {
    const config = parseClientConfig(10, parseJavaJson('{"domain":"http://a<b>","basePath":"/t","@class":"x","extra":1}'));
    const local = 'cn.iocoder.yudao.module.infra.framework.file.core.client.local.LocalFileClientConfig';
    expect(config.toJson()).toBe(`{"@class":"${local}","basePath":"/t","domain":"http://a<b>"}`);
    expect(Object.keys(config.toResponse())).toEqual(['@class', 'basePath', 'domain']);
  });

  it('generateUploadPath：[目录/]yyyyMMdd/文件名，日期按服务时区', () => {
    const clock = new ZoneClock('Asia/Shanghai');
    // 2026-12-07T16:30:00Z 在上海已是 12 月 8 日
    const now = new Date(Date.UTC(2026, 11, 7, 16, 30));
    const cases: Array<[string, string, string]> = [
      ['a.png', '', '20261208/a.png'],
      ['a.png', 'avatar', 'avatar/20261208/a.png'],
      ['a.png', 'editor-default-image/x', 'editor-default-image/x/20261208/a.png'],
      ['', '', 'INVALID'],
      ['a/b.png', '', 'INVALID'],
      ['a.png', '/abs', 'INVALID'],
      ['a.png', 'a/../b', 'INVALID'],
      ['a.png', 'a/', 'INVALID'],
      ['..', '', 'INVALID'],
    ];
    for (const [name, directory, want] of cases) {
      let got: string;
      try {
        got = generateUploadPath(name, directory, clock, now);
      } catch {
        got = 'INVALID';
      }
      expect(got, `${name} ${directory}`).toBe(want);
    }
  });
});

describe('上传类型校验与下载响应头（对照 Java 探针）', () => {
  function uploadResult(head: Uint8Array, name: string): string {
    const fileType = detect(head, name);
    try {
      validateContentType(fileType, name);
    } catch (error) {
      if (error instanceof ServiceException && error.code === ErrorCodes.FILE_TYPE_NOT_ALLOWED.code) {
        return `${fileType} NOT_ALLOWED`;
      }
      return `${fileType} ERR ${(error as Error).message}`;
    }
    return `${fileType} OK ${appendExtension(name, fileType)}`;
  }

  function attachResult(data: Buffer, name: string): string {
    const headers = attachmentHeaders(name, data);
    expect(headers['X-Content-Type-Options']).toBe('nosniff');
    let result = `${headers['Content-Type']} ${headers['Content-Disposition']!.split(';', 1)[0]}`;
    if (headers['Content-Security-Policy'] === 'sandbox') {
      result += ' sandbox';
    }
    return result;
  }

  it('upload_probe.tsv.gz 377×59 条逐条一致', () => {
    const corpus = new Map(
      [...readZip(readFileSync(new URL('../filetype/testdata/corpus.zip', TESTDATA)))].map(([name, data]) => [name.slice(name.lastIndexOf('/') + 1), data]),
    );
    const lines = gunzipSync(readFileSync(new URL('upload_probe.tsv.gz', TESTDATA)))
      .toString('utf8')
      .split('\n')
      .filter((line) => line !== '');
    expect(lines).toHaveLength(377 * 59);
    const failures: string[] = [];
    for (const line of lines) {
      const fields = line.split('\t');
      expect(fields).toHaveLength(4);
      const [id, name, wantUpload, wantAttach] = fields as [string, string, string, string];
      const data = corpus.get(id);
      expect(data, id).toBeDefined();
      const buffer = Buffer.from(data!);
      const upload = uploadResult(buffer.subarray(0, DETECT_LIMIT), name);
      if (upload !== wantUpload) {
        failures.push(`upload ${id} ${JSON.stringify(name)} = ${upload}，Java ${wantUpload}`);
      }
      const attach = attachResult(buffer, name);
      if (attach !== wantAttach) {
        failures.push(`attach ${id} ${JSON.stringify(name)} = ${attach}，Java ${wantAttach}`);
      }
    }
    expect(failures.slice(0, 20)).toEqual([]);
  }, 120_000);

  it('contentDisposition', () => {
    const cases: Array<[string, string]> = [
      ['a.png', `inline;filename="a.png";filename*=UTF-8''a.png`],
      ['中文 a.png', `inline;filename="__ a.png";filename*=UTF-8''%E4%B8%AD%E6%96%87%20a.png`],
      ['a"b\\c.png', `inline;filename="a\\"b\\\\c.png";filename*=UTF-8''a%22b%5Cc.png`],
      ['\u{1F600}.png', `inline;filename="__.png";filename*=UTF-8''%F0%9F%98%80.png`],
      ['', `inline;filename="download";filename*=UTF-8''`],
    ];
    for (const [filename, want] of cases) {
      expect(contentDisposition('inline', filename)).toBe(want);
    }
  });
});

describe('LOCAL 存储器', () => {
  const dirs: string[] = [];
  afterEach(() => {
    for (const dir of dirs.splice(0)) {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  function tempDir(): string {
    const dir = mkdtempSync(join(tmpdir(), 'yudao-node-file-'));
    dirs.push(dir);
    return dir;
  }

  it('上传自动建目录、覆盖同名文件、不留临时文件，读取与删除', async () => {
    const base = join(tempDir(), 'store');
    const client = new LocalFileClient(7n, base, 'http://h');
    expect(await client.upload(Buffer.from('one'), 'a/b/c 1.txt')).toBe('http://h/admin-api/infra/file/7/get/a/b/c%201.txt');
    await client.upload(Buffer.from('two'), 'a/b/c 1.txt');
    expect((await client.read('a/b/c 1.txt'))?.toString()).toBe('two');
    expect(readdirSync(join(base, 'a', 'b'))).toEqual(['c 1.txt']);
    // 不存在、某一级不是文件、目录本身：null
    expect(await client.read('a/b/none.txt')).toBeNull();
    expect(await client.read('a/b/c 1.txt/x')).toBeNull();
    expect(await client.read('a/b')).toBeNull();
    // 删除目录（递归）、删除不存在的路径都不报错
    await client.delete('a');
    await client.delete('a/none');
    expect(await client.read('a/b/c 1.txt')).toBeNull();
    // basePath 不存在时读、删都按不存在处理
    const missing = new LocalFileClient(7n, join(tempDir(), 'missing'), 'http://h');
    expect(await missing.read('x.txt')).toBeNull();
    await missing.delete('x.txt');
  });

  it('路径不合法时报「文件路径不正确」', async () => {
    const client = new LocalFileClient(7n, tempDir(), 'http://h');
    for (const path of ['../x.txt', '/abs.txt', 'a//b.txt', 'a/./b.txt', '']) {
      await expect(client.read(path), path).rejects.toMatchObject({ code: ErrorCodes.FILE_PATH_INVALID.code });
    }
  });

  it('经符号链接越出 basePath 时拒绝读写', async () => {
    const root = tempDir();
    const base = join(root, 'store');
    const outside = join(root, 'outside');
    mkdirSync(base);
    mkdirSync(outside);
    writeFileSync(join(outside, 'secret.txt'), 'outside');
    symlinkSync(outside, join(base, 'link'));
    const client = new LocalFileClient(7n, base, 'http://h');
    await expect(client.read('link/secret.txt')).rejects.toThrow('越出');
    await expect(client.upload(Buffer.from('x'), 'link/new.txt')).rejects.toThrow('越出');
    expect(readdirSync(outside)).toEqual(['secret.txt']);
  });
});
