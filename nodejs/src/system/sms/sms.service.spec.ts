import type { Request } from 'express';
import { describe, expect, it } from 'vitest';

import { ServiceException } from '../../framework/common/exception/service-exception.js';
import { JavaValue, parseJavaJson } from '../../framework/common/util/json/json-value.js';
import { formPostBody, javaUrlEncode } from '../../framework/web/binding/params.js';
import { initRequestState } from '../../framework/web/request-state.js';
import { loadConfig } from '../../config.js';
import { defaultSmsCodeConfig, validateSmsCodeRange } from './code/sms-code.config.js';
import { formatSmsCode } from './code/sms-code.service.js';
import { maskStoredCode } from './sms.dto.js';
import type { SmsTemplate } from './sms.repository.js';
import { buildTemplateParams } from './sms.service.js';

function template(params: string | null): SmsTemplate {
  return {
    id: 7n,
    type: 1,
    status: 0,
    code: 'tpl',
    name: 'n',
    content: 'c',
    params,
    remark: null,
    apiTemplateId: 'a',
    channelId: 1n,
    channelCode: 'DEBUG_DING_TALK',
    createTime: new Date(0),
  };
}

function messageOf(work: () => unknown): string {
  try {
    work();
  } catch (error) {
    return error instanceof ServiceException ? `${error.code}:${error.message}` : `system:${(error as Error).message}`;
  }
  return 'ok';
}

describe('buildTemplateParams', () => {
  it('按模板参数名的顺序（可重复）取值', () => {
    const params = buildTemplateParams(template('["b","a","b"]'), parseJavaJson('{"a":1,"b":"x","c":null}'));
    expect(params.map((param) => [param.key, param.value.toJavaString()])).toEqual([
      ['b', 'x'],
      ['a', '1'],
      ['b', 'x'],
    ]);
  });

  it('缺参数、null 参数名、templateParams 为 null 与 params 列为 NULL', () => {
    expect(messageOf(() => buildTemplateParams(template('["a","b"]'), parseJavaJson('{"a":1,"b":null}')))).toBe(
      '1002013001:模板参数(b)缺失',
    );
    expect(messageOf(() => buildTemplateParams(template('[null]'), parseJavaJson('{}')))).toBe('1002013001:模板参数(null)缺失');
    expect(messageOf(() => buildTemplateParams(template('["a"]'), JavaValue.NULL))).toMatch(/^system:/);
    expect(messageOf(() => buildTemplateParams(template(null), parseJavaJson('{}')))).toMatch(/^system:/);
    expect(buildTemplateParams(template('[]'), JavaValue.NULL)).toEqual([]);
  });
});

describe('maskStoredCode', () => {
  it('验证码模板遮蔽参数与正文里的验证码', () => {
    const [params, content] = maskStoredCode('admin-sms-login', parseJavaJson('{"code":"123456","x":1}'), '验证码123456，再说一次123456');
    expect(params.toJson()).toBe('{"code":"******","x":1}');
    expect(content).toBe('验证码******，再说一次******');
  });

  it('数字验证码按 Java toString 替换；已遮蔽、缺 code 与其它模板原样', () => {
    const [params, content] = maskStoredCode('admin-reset-password', parseJavaJson('{"code":1234}'), '码1234');
    expect([params.toJson(), content]).toEqual(['{"code":"******"}', '码******']);
    expect(maskStoredCode('admin-sms-login', parseJavaJson('{"code":"******"}'), '码******')[1]).toBe('码******');
    expect(maskStoredCode('admin-sms-login', parseJavaJson('{"x":1}'), '码1')[0].toJson()).toBe('{"x":1}');
    expect(maskStoredCode('admin-sms-login', JavaValue.NULL, '码')[0].isNull).toBe(true);
    const [other, otherContent] = maskStoredCode('e2e', parseJavaJson('{"code":"9"}'), '码9');
    expect([other.toJson(), otherContent]).toEqual(['{"code":"9"}', '码9']);
  });
});

describe('验证码配置', () => {
  it('位数取结束值的位数（String.format("%0Nd")）', () => {
    expect(formatSmsCode(42, 999_999)).toBe('000042');
    expect(formatSmsCode(9999, 9999)).toBe('9999');
    expect(formatSmsCode(5, 0)).toBe('5');
  });

  it('范围校验与环境变量', () => {
    expect(validateSmsCodeRange(0, 0)).toBeNull();
    expect(validateSmsCodeRange(5, 4)).toBe('验证码范围的起始值不能大于结束值');
    expect(validateSmsCodeRange(0, 1_000_000)).toBe('验证码范围的结束值不能超过 999999（验证码列宽 6）');
    const base = { YUDAO_DATABASE_URL: 'mysql://u:p@127.0.0.1:3306/db' };
    expect(loadConfig(base).smsCode).toEqual({ beginCode: 100_000, endCode: 999_999 });
    expect(loadConfig({ ...base, YUDAO_SMS_CODE_BEGIN: '+9999', YUDAO_SMS_CODE_END: '9999' }).smsCode).toEqual({
      beginCode: 9999,
      endCode: 9999,
    });
    expect(() => loadConfig({ ...base, YUDAO_SMS_CODE_BEGIN: '-1' })).toThrow('YUDAO_SMS_CODE_BEGIN 只能是非负整数');
    expect(() => loadConfig({ ...base, YUDAO_SMS_CODE_END: 'x' })).toThrow('YUDAO_SMS_CODE_END 只能是非负整数');
    expect(() => loadConfig({ ...base, YUDAO_SMS_CODE_BEGIN: '7', YUDAO_SMS_CODE_END: '6' })).toThrow(
      'YUDAO_SMS_CODE_BEGIN、YUDAO_SMS_CODE_END 不合法：验证码范围的起始值不能大于结束值',
    );
    expect(defaultSmsCodeConfig(1, 2)).toMatchObject({ sendMaximumPerDay: 10, validateMaximumQuantity: 5, beginCode: 1, endCode: 2 });
  });
});

describe('formPostBody', () => {
  function request(method: string, url: string, contentType: string | undefined, body: string): Request {
    const req = { method, originalUrl: url, headers: contentType === undefined ? {} : { 'content-type': contentType } } as unknown as Request;
    initRequestState(req, {
      tenantId: null,
      tenantIgnore: false,
      loginUser: null,
      backend: null as never,
      pendingPermissions: null,
      body: { bytes: Buffer.from(body, 'utf8'), overflow: false },
      formParams: null,
    });
    return req;
  }

  it('按名字首次出现的顺序（查询串在前）重拼参数，名字与值按 URLEncoder 编码', () => {
    const req = request('POST', '/cb?b=1&a=%E4%BD%A0', 'application/x-www-form-urlencoded; charset=UTF-8', 'a=2&c=x+y*~&b=3&[]=');
    expect(formPostBody(req)).toBe('b=1&b=3&a=%E4%BD%A0&a=2&c=x+y*%7E&%5B%5D=');
  });

  it('只对 POST 且 Content-Type 含表单类型（区分大小写）的请求', () => {
    expect(formPostBody(request('PUT', '/cb', 'application/x-www-form-urlencoded', 'a=1'))).toBeNull();
    expect(formPostBody(request('POST', '/cb', 'Application/X-WWW-Form-Urlencoded', 'a=1'))).toBeNull();
    expect(formPostBody(request('POST', '/cb', 'application/json', '{}'))).toBeNull();
    expect(formPostBody(request('POST', '/cb', 'application/x-www-form-urlencoded', ''))).toBe('');
  });

  it('URLEncoder：字母数字与 .-*_ 原样，空格为 +，其余按 UTF-8 字节大写 %XX', () => {
    expect(javaUrlEncode('aZ09.-*_ ~!/é\u{1f600}')).toBe('aZ09.-*_+%7E%21%2F%C3%A9%F0%9F%98%80');
  });
});
