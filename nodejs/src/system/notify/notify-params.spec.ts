import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import { ServiceException, SystemError } from '../../framework/common/exception/service-exception.js';
import { JavaJsonSyntaxError, type JavaValue } from '../../framework/common/util/json/json-value.js';
import { readJavaMapMember } from '../../framework/web/binding/map-body.js';
import { decodeParams, decodeTemplateParams, encodeParams, formatNotifyTemplateContent, parseTemplateContentParams } from './notify-params.js';

/**
 * testdata/notify-probe.jsonl 是 Go 的 output/go/notify-probe/result.jsonl：NotifyProbe 在 Jackson 2.21.4、hutool-all 5.8.48、
 * JDK 17 上的实跑结果，覆盖请求体里 templateParams 的读取与报错、模板内容的参数名、参数缺失校验、StrUtil.format 的结果、
 * 写库的 JSON 与读回后响应的 JSON。
 */
interface ProbeRow {
  content: string;
  body: string;
  params: string[];
  result: string;
  missing?: string | null;
  formatted?: string;
  stored?: string;
  response?: string;
}

const rows: ProbeRow[] = readFileSync(new URL('./testdata/notify-probe.jsonl', import.meta.url), 'utf8')
  .split('\n')
  .filter((line) => line !== '')
  .map((line) => JSON.parse(line) as ProbeRow);

/** JDK 17 Double#toString 不是最短表示的值（1e23），这些用例只比对读取与参数校验。 */
const KNOWN_DOUBLE = ['1e23'];

describe('站内信发送与 Java 实跑对照', () => {
  it('用例数量', () => {
    expect(rows.length).toBe(55);
  });

  it.each(rows.map((row, index) => [index, row] as const))('用例 %i', (_index, row) => {
    expect(parseTemplateContentParams(row.content)).toEqual(row.params);
    let templateParams: JavaValue;
    try {
      templateParams = readJavaMapMember(Buffer.from(row.body, 'utf8'), 'templateParams');
    } catch (error) {
      expect(row.result, row.body).not.toMatch(/^(ok|null)$/);
      expect(error, row.body).toBeInstanceOf(ServiceException);
      expect((error as ServiceException).message).toBe(row.result);
      return;
    }
    if (row.result === 'null') {
      expect(templateParams.isNull, row.body).toBe(true);
      return;
    }
    expect(row.result, row.body).toBe('ok');
    const missing = row.params.find((key) => templateParams.get(key).isNull) ?? '';
    expect(missing, row.body).toBe(row.missing ?? '');
    if (KNOWN_DOUBLE.some((marker) => row.body.includes(marker))) {
      return;
    }
    expect(formatNotifyTemplateContent(row.content, templateParams), row.body).toBe(row.formatted);
    const stored = templateParams.toJson();
    expect(stored, row.body).toBe(row.stored);
    expect(decodeTemplateParams(stored).toJson(), row.body).toBe(row.response);
  });

  it('1e23 与 JDK 17 的已知差异：这里输出最短十进制', () => {
    const value = readJavaMapMember(Buffer.from('{"templateParams":{"amount":1e23}}'), 'templateParams');
    expect(value.toJson()).toBe('{"amount":1.0E23}'); // JDK 17：9.999999999999999E22
  });
});

describe('templateParams 的读取', () => {
  it('对象成员保持顺序，数组下标形式的键不重排', () => {
    const value = readJavaMapMember(Buffer.from('{"templateParams":{"b":"x","2":"y","a":"z","1":"w"}}'), 'templateParams');
    expect(value.toJson()).toBe('{"b":"x","2":"y","a":"z","1":"w"}');
  });

  it('开头的 BOM 跳过，没有该成员时为 null', () => {
    const bom = Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), Buffer.from('{"templateParams":{"a":1}}')]);
    expect(readJavaMapMember(bom, 'templateParams').toJson()).toBe('{"a":1}');
    expect(readJavaMapMember(Buffer.from('{"userId":1}'), 'templateParams').isNull).toBe(true);
  });

  it('重复的 templateParams 取最后一个', () => {
    expect(readJavaMapMember(Buffer.from('{"templateParams":{"a":1},"templateParams":{"b":2}}'), 'templateParams').toJson()).toBe('{"b":2}');
  });

  it('超出 Jackson 的读取上限按系统异常', () => {
    const deep = `{"templateParams":{"a":${'['.repeat(1000)}${']'.repeat(1000)}}}`;
    expect(() => readJavaMapMember(Buffer.from(deep), 'templateParams')).toThrow(SystemError);
  });

  it('只含不大于 U+0020 的字符串报「请求参数类型错误:」，其它标量与数组报字段名', () => {
    const msg = (body: string): string => {
      try {
        readJavaMapMember(Buffer.from(body), 'templateParams');
      } catch (error) {
        return (error as ServiceException).message;
      }
      return 'ok';
    };
    expect(msg('{"templateParams":""}')).toBe('请求参数类型错误:');
    expect(msg('{"templateParams":" \\t\\n\\u0001"}')).toBe('请求参数类型错误:');
    expect(msg('{"templateParams":"\\u00a0"}')).toBe('请求参数类型错误:templateParams');
    expect(msg('{"templateParams":"x"}')).toBe('请求参数类型错误:templateParams');
    expect(msg('{"templateParams":[]}')).toBe('请求参数类型错误:templateParams');
    expect(msg('{"templateParams":1}')).toBe('请求参数类型错误:templateParams');
    expect(msg('{"templateParams":false}')).toBe('请求参数类型错误:templateParams');
  });
});

describe('params 列（List<String> + JacksonTypeHandler）', () => {
  it('写入：字符串按 Jackson 转义', () => {
    const text = encodeParams(['a', 'b"c', ' \t']);
    expect(text).toBe('["a","b\\"c"," \\t"]');
    expect(encodeParams([])).toBe('[]');
  });

  it('读取：数字取输入原文、布尔转文本、null 保留，对象与数组报错', () => {
    // 空白按 Character.isWhitespace（U+001C 算空白，U+00A0 不算）；第一个根值之后的文本与第二个根值忽略
    const cases: Array<[string | null, string | 'error']> = [
      [encodeParams(['a', 'b"c', ' \t']), '["a","b\\"c"," \\t"]'],
      ['[1,true,null]', '["1","true",null]'],
      ['[1.0,false,"x"]', '["1.0","false","x"]'],
      [' [ 1E5 , -0 ,12345678901234567890] ', '["1E5","-0","12345678901234567890"]'],
      ['[]', '[]'],
      ['null', 'null'],
      [null, 'null'],
      ['', 'null'],
      ['  \t\n', 'null'],
      ['\u001c', 'null'],
      ['[{}]', 'error'],
      ['[[1]]', 'error'],
      ['{"a":1}', 'error'],
      ['\u00a0', 'error'],
      ['["a"] ignored', '["a"]'],
      ['["a"] ["b"]', '["a"]'],
      ['[7, true, null] trailing', '["7","true",null]'],
      ['[1.50]{', '["1.50"]'],
      ['null x', 'null'],
      ['[{}] ["a"]', 'error'],
    ];
    for (const [column, want] of cases) {
      let got: string;
      try {
        const params = decodeParams(column);
        got = params === null ? 'null' : `[${params.map((param) => (param === null ? 'null' : JSON.stringify(param))).join(',')}]`;
      } catch (error) {
        expect(error instanceof SystemError || error instanceof JavaJsonSyntaxError, JSON.stringify(column)).toBe(true);
        got = 'error';
      }
      expect(got, JSON.stringify(column)).toBe(want);
    }
  });
});

describe('参数名与内容格式化', () => {
  it('参数名按 `\\{(.*?)}`，点号不匹配行终止符', () => {
    expect(parseTemplateContentParams('你好 {name}，订单 {id}')).toEqual(['name', 'id']);
    expect(parseTemplateContentParams('{a}{b}{a}')).toEqual(['a', 'b', 'a']);
    expect(parseTemplateContentParams('{}{a}')).toEqual(['', 'a']);
    expect(parseTemplateContentParams('{{a}}')).toEqual(['{a']);
    expect(parseTemplateContentParams('{a\nb}{c}')).toEqual(['c']);
    expect(parseTemplateContentParams('{a\u2028b}{c}')).toEqual(['c']);
    expect(parseTemplateContentParams('{a\u2029}{c}')).toEqual(['c']);
    expect(parseTemplateContentParams('{a\u0085b}{c}')).toEqual(['c']);
    expect(parseTemplateContentParams('{a\tb}{c}')).toEqual(['a\tb', 'c']);
    expect(parseTemplateContentParams('{a\u000bb}{\nc}')).toEqual(['a\u000bb']);
    expect(parseTemplateContentParams('无参数')).toEqual([]);
  });

  it('格式化：依次替换，值里的 `$` 不被解释，null 值跳过，参数不是对象时原样返回', () => {
    const params = (json: string) => readJavaMapMember(Buffer.from(`{"templateParams":${json}}`), 'templateParams');
    expect(formatNotifyTemplateContent('{a}{b}', params('{"b":"{a}","a":"X"}'))).toBe('XX');
    expect(formatNotifyTemplateContent('{a}', params('{"a":"$1\\\\"}'))).toBe('$1\\');
    expect(formatNotifyTemplateContent('{a} {b}', params('{"a":null,"b":2}'))).toBe('{a} 2');
    expect(formatNotifyTemplateContent('{a}', params('null'))).toBe('{a}');
  });
});
