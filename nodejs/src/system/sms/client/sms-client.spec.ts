import http from 'node:http';
import type { AddressInfo } from 'node:net';

import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest';

import { quoteJson } from '../../../framework/apilog/json.js';
import { ZoneClock } from '../../../framework/db/zone-clock.js';
import { parseJavaJson } from '../../../framework/common/util/json/json-value.js';
import { readFileSync } from 'node:fs';
import { percentCode, type KeyValue, SmsJavaError, zoneWallClock } from '../hutool.js';
import { rootCauseMessage, SmsChannelError, type SmsChannelProperties, type SmsClient, type SmsClientOptions, type SmsReceiveResult, type SmsSendResult, type SmsTemplateResult } from './sms-client.js';
import { qiniuSendBody } from './qiniu-sms-client.js';
import { combinedKeyParts, createSmsClient } from './sms-client-factory.js';
import { SmsChannelCode } from '../../enums/sms-channel.js';

// Java SmsSignProbe 按各客户端源码逐行转写后的输出（与 Go client_test.go 的 javaVectors 相同），固定了时间、随机数与密钥：
// 阿里云、华为云、七牛云的时间为 2026-12-05T04:05:06Z，腾讯云与钉钉为 2025-12-05T04:05:06Z（毫秒 1764907506000）。
const JAVA_VECTORS: Record<string, string> = {
  ALIYUN_QUERY:
    'OutId=1024&PhoneNumbers=15601691300&SignName=%E8%8A%8B%E9%81%93%E6%BA%90%E7%A0%81&TemplateCode=SMS_207945135&TemplateParam=%7B%22code%22%3A9527%2C%22name%22%3A%22%E8%8A%8B%20%E9%81%93%2A~%22%7D',
  ALIYUN_AUTH:
    'ACS3-HMAC-SHA256 Credential=LTAIkey, SignedHeaders=host;x-acs-action;x-acs-content-sha256;x-acs-date;x-acs-signature-nonce;x-acs-version, Signature=9c2ad970ff680809f2670eac5ad4d997eb21eca66964f2ec303cb3c1aaba6251',
  TENCENT_BODY:
    '{"PhoneNumberSet":["15601691300"],"SignName":"芋道源码","SmsSdkAppId":"1400000001","TemplateId":"1234567","TemplateParamSet":["9527","芋 道"]}',
  TENCENT_AUTH:
    'TC3-HMAC-SHA256 Credential=AKIDsecretId/2025-12-05/sms/tc3_request, SignedHeaders=content-type;host;x-tc-action, Signature=1d2d30911da5ad4013ce3d455fdd2dbfddaedbf1d56253a170157a9fa163580d',
  TENCENT_TEMPLATE_BODY: '{"International":0,"TemplateIdSet":[1234567]}',
  HUAWEI_BODY:
    'from=8824000001&to=15601691300&templateId=tpl+id&templateParas=%5B%229527%22%2C%22%E8%8A%8B+%E9%81%93%22%5D&statusCallback=https%3A%2F%2Fexample.com%2Fcb%3Fa%3D1&extend=1024',
  HUAWEI_AUTH:
    'SDK-HMAC-SHA256 Access=hwAppKey, SignedHeaders=content-type;host;x-sdk-date, Signature=0cd72680354351f6c1006cc83d5144c190bf7a89e86d69dd2aa78db6ca6ca112',
  QINIU_BODY: '{"template_id":"tpl-1","mobile":"15601691300","parameters":{"code":9527,"name":"芋 道"},"seq":"1024"}',
  QINIU_AUTH: 'Qiniu qnAccess:alYPgdF97vugJbHqxmfOKbL-xZQ',
  QINIU_GET_AUTH: 'Qiniu qnAccess:Gdk0qEf3sBXb-39-rEnUD_HxL-I',
  DINGTALK_SIGN: 'rnI53A1TVzN+hVwpm7w9KhCQ3iP0DbTrq+FOlYYDsdI=',
  DINGTALK_CONTENT: '【模拟短信】\n手机号：15601691300\n短信日志编号：1024\n模板参数：{code=9527, name=芋 道}',
};

const ALIYUN_TIME = Date.UTC(2026, 11, 5, 4, 5, 6);
const TENCENT_TIME = Date.UTC(2025, 11, 5, 4, 5, 6);
const FIXED_NONCE = '0f8fad5b-d9cb-469f-a165-70867728950e';
const FIXED_SERIAL_NO = '11111111-2222-4333-8444-555555555555';
const SECRET_MARKER = 'SECRET_TOKEN_123';
const NOT_JSON = '响应不是合法的 JSON';
const WALL_CLOCK = zoneWallClock(new ZoneClock('Asia/Shanghai'), () => ALIYUN_TIME);

// ========== 假渠道服务 ==========

interface Captured {
  method: string;
  host: string;
  path: string;
  rawQuery: string;
  body: string;
  headers: http.IncomingHttpHeaders;
}

type Handler = (request: http.IncomingMessage, response: http.ServerResponse) => void;

function respond(status: number, body: string): Handler {
  return (_request, response) => {
    response.writeHead(status);
    response.end(body);
  };
}

const fake = {
  server: null as http.Server | null,
  base: '',
  requests: [] as Captured[],
  handler: respond(200, '{}'),
  last(): Captured {
    const request = this.requests[this.requests.length - 1];
    if (request === undefined) {
      throw new Error('渠道没有收到请求');
    }
    return request;
  },
  rewrite(raw: string): string {
    const rest = raw.slice(raw.indexOf('://') + 3);
    const at = rest.search(/[/?]/);
    return at >= 0 ? fake.base + rest.slice(at) : fake.base;
  },
};

beforeAll(async () => {
  fake.server = http.createServer((request, response) => {
    const chunks: Buffer[] = [];
    request.on('data', (chunk: Buffer) => chunks.push(chunk));
    request.on('end', () => {
      const url = request.url ?? '';
      const question = url.indexOf('?');
      fake.requests.push({
        method: request.method ?? '',
        host: request.headers.host ?? '',
        path: question < 0 ? url : url.slice(0, question),
        rawQuery: question < 0 ? '' : url.slice(question + 1),
        body: Buffer.concat(chunks).toString('utf8'),
        headers: request.headers,
      });
      fake.handler(request, response);
    });
  });
  await new Promise<void>((resolve) => fake.server?.listen(0, '127.0.0.1', resolve));
  fake.base = `http://127.0.0.1:${(fake.server.address() as AddressInfo).port}`;
});

afterAll(async () => {
  await new Promise<void>((resolve) => fake.server?.close(() => resolve()));
});

beforeEach(() => {
  fake.requests = [];
  fake.handler = respond(200, '{}');
});

function options(now: number, extra: Partial<SmsClientOptions> = {}): SmsClientOptions {
  return { wallClock: WALL_CLOCK, now: () => now, uuid: () => FIXED_NONCE, rewriteUrl: fake.rewrite, ...extra };
}

function client(props: SmsChannelProperties, now: number, extra: Partial<SmsClientOptions> = {}): SmsClient {
  return createSmsClient(props, options(now, extra));
}

function params(...pairs: string[]): KeyValue[] {
  const result: KeyValue[] = [];
  for (let i = 0; i + 1 < pairs.length; i += 2) {
    result.push({ key: pairs[i] as string, value: parseJavaJson(pairs[i + 1] as string) });
  }
  return result;
}

function props(code: string, apiKey: string | null, apiSecret: string | null, extra: Partial<SmsChannelProperties> = {}): SmsChannelProperties {
  return { id: 1n, code, signature: null, apiKey, apiSecret, callbackUrl: null, ...extra };
}

const aliyun = (): SmsChannelProperties => props(SmsChannelCode.ALIYUN, 'LTAIkey', 'aliSecret', { signature: '芋道源码' });
const tencent = (): SmsChannelProperties => props(SmsChannelCode.TENCENT, 'AKIDsecretId 1400000001', 'tcSecret', { signature: '芋道源码' });
const huawei = (): SmsChannelProperties =>
  props(SmsChannelCode.HUAWEI, 'hwAppKey 8824000001', 'hwSecret', { signature: 'sign', callbackUrl: 'https://example.com/cb?a=1' });
const qiniu = (): SmsChannelProperties => props(SmsChannelCode.QINIU, 'qnAccess', 'qnSecret');
const dingTalk = (): SmsChannelProperties => props(SmsChannelCode.DEBUG_DING_TALK, SECRET_MARKER, 'SECdingSecret');

function text(value: string | null): string {
  return value === null ? 'nil' : JSON.stringify(value);
}

function describeSend(r: SmsSendResult): string {
  return [String(r.success), text(r.apiCode), text(r.apiMsg), text(r.apiRequestId), text(r.serialNo)].join(' ');
}

function describeTemplate(r: SmsTemplateResult | null): string {
  if (r === null) {
    return '<nil>';
  }
  return [text(r.id), text(r.content), r.auditStatus === null ? 'nil' : String(r.auditStatus), text(r.auditReason)].join(' ');
}

function describeReceive(r: SmsReceiveResult): string {
  return [
    r.success === null ? 'nil' : String(r.success),
    text(r.errorCode),
    text(r.errorMsg),
    text(r.mobile),
    r.receiveTime === null ? 'nil' : r.receiveTime.toJavaString(),
    text(r.serialNo),
    r.logId === null ? 'nil' : String(r.logId),
  ].join(' ');
}

async function errorOf(run: () => unknown): Promise<string> {
  try {
    await run();
  } catch (error) {
    if (error instanceof SmsJavaError) {
      return error.message;
    }
    return `<${(error as Error).message}>`;
  }
  return '<无错误>';
}

// ========== 与 Java 签名向量逐字节比对 ==========

describe('与 Java 签名向量逐字节比对', () => {
  it('阿里云发送', async () => {
    fake.handler = respond(200, '{"Code":"OK","Message":"OK","BizId":"b1","RequestId":"r1"}');
    const result = await client(aliyun(), ALIYUN_TIME).sendSms(1024n, '15601691300', 'SMS_207945135', params('code', '9527', 'name', '"芋 道*~"'));
    const got = fake.last();
    expect(got.rawQuery).toBe(JAVA_VECTORS.ALIYUN_QUERY);
    expect(got.headers.authorization).toBe(JAVA_VECTORS.ALIYUN_AUTH);
    expect([got.method, got.host, got.path, got.body]).toEqual(['POST', 'dysmsapi.aliyuncs.com', '/', '']);
    expect(got.headers['x-acs-action']).toBe('SendSms');
    expect(got.headers['x-acs-version']).toBe('2017-05-25');
    expect(got.headers['x-acs-date']).toBe('2026-12-05T04:05:06Z');
    expect(got.headers['x-acs-signature-nonce']).toBe(FIXED_NONCE);
    expect(got.headers['x-acs-content-sha256']).toBe('e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855');
    expect(got.headers['content-type']).toBe('application/x-www-form-urlencoded;charset=UTF-8');
    expect(describeSend(result)).toBe('true "OK" "OK" "r1" "b1"');
  });

  it('腾讯云发送与模板查询', async () => {
    fake.handler = respond(
      200,
      '{"Response":{"SendStatusSet":[{"SerialNo":"s1","PhoneNumber":"+8615601691300","Fee":1,"Code":"Ok","Message":"send success"}],"RequestId":"r1"}}',
    );
    const tc = client(tencent(), TENCENT_TIME);
    const result = await tc.sendSms(1024n, '15601691300', '1234567', params('code', '9527', 'name', '"芋 道"'));
    const got = fake.last();
    expect(got.body).toBe(JAVA_VECTORS.TENCENT_BODY);
    expect(got.headers.authorization).toBe(JAVA_VECTORS.TENCENT_AUTH);
    expect([got.method, got.host, got.path]).toEqual(['POST', 'sms.tencentcloudapi.com', '/']);
    expect(got.headers['content-type']).toBe('application/json; charset=utf-8');
    expect(got.headers['x-tc-action']).toBe('SendSms');
    expect(got.headers['x-tc-timestamp']).toBe('1764907506');
    expect(got.headers['x-tc-version']).toBe('2021-01-11');
    expect(got.headers['x-tc-region']).toBe('ap-guangzhou');
    expect(describeSend(result)).toBe('true nil "send success" "r1" "s1"');

    fake.handler = respond(
      200,
      '{"Response":{"DescribeTemplateStatusSet":[{"TemplateId":1234567,"TemplateContent":"验证码{1}","StatusCode":0,"ReviewReply":""}],"RequestId":"r"}}',
    );
    const template = await tc.getSmsTemplate('1234567');
    expect(fake.last().body).toBe(JAVA_VECTORS.TENCENT_TEMPLATE_BODY);
    expect(fake.last().headers['x-tc-action']).toBe('DescribeSmsTemplateList');
    expect(describeTemplate(template)).toBe('"1234567" "验证码{1}" 2 ""');
  });

  it('华为云发送', async () => {
    fake.handler = respond(
      200,
      '{"code":"000000","description":"Success","result":[{"total":1,"originTo":"+8615601691300","createTime":"2026-12-05T04:05:06Z","from":"8824000001","smsMsgId":"m1","countryId":"CN","status":"000000"}]}',
    );
    const result = await client(huawei(), ALIYUN_TIME).sendSms(1024n, '15601691300', 'tpl id', params('code', '9527', 'name', '"芋 道"'));
    const got = fake.last();
    expect(got.body).toBe(JAVA_VECTORS.HUAWEI_BODY);
    expect(got.headers.authorization).toBe(JAVA_VECTORS.HUAWEI_AUTH);
    expect([got.method, got.host, got.path]).toEqual(['POST', 'smsapi.cn-north-4.myhuaweicloud.com:443', '/sms/batchSendSms/v1']);
    expect(got.headers['x-sdk-date']).toBe('20261205T040506Z');
    expect(got.headers['content-type']).toBe('application/x-www-form-urlencoded');
    expect(describeSend(result)).toBe('true "000000" nil nil "m1"');
  });

  it('七牛云发送与模板查询', async () => {
    fake.handler = respond(200, '{"message_id":"m1"}');
    const qn = client(qiniu(), ALIYUN_TIME);
    const result = await qn.sendSms(1024n, '15601691300', 'tpl-1', params('code', '9527', 'name', '"芋 道"'));
    let got = fake.last();
    expect(got.body).toBe(JAVA_VECTORS.QINIU_BODY);
    expect(got.headers.authorization).toBe(JAVA_VECTORS.QINIU_AUTH);
    expect([got.method, got.host, got.path]).toEqual(['POST', 'sms.qiniuapi.com', '/v1/message/single']);
    expect(got.headers['x-qiniu-date']).toBe('20261205T040506Z');
    expect(got.headers['content-type']).toBe('application/json');
    expect(describeSend(result)).toBe('true nil nil nil "m1"');

    // 模板查询：GET，签名里没有请求体
    fake.handler = respond(200, '{"id":"tpl-1","template":"验证码${code}","audit_status":"passed","reject_reason":""}');
    const template = await qn.getSmsTemplate('tpl-1');
    got = fake.last();
    expect(got.headers.authorization).toBe(JAVA_VECTORS.QINIU_GET_AUTH);
    expect([got.method, got.path, got.body]).toEqual(['GET', '/v1/template/tpl-1', '']);
    expect(describeTemplate(template)).toBe('"tpl-1" "验证码${code}" 2 ""');
  });

  it('七牛 parameters 的写出与 Java 探针一致（HashMap 键序，null 不写）', () => {
    const probe = readFileSync(new URL('../testdata/hutool-probe.txt', import.meta.url), 'utf8')
      .split('\n')
      .map((line) => line.split('\t'))
      .filter((parts) => parts[0] === 'QINIU_BODY');
    expect(probe).toHaveLength(4);
    const extract = (body: string): string => {
      const start = body.indexOf('"parameters":');
      const end = body.lastIndexOf(',"seq"');
      return body.slice(start, end < 0 ? body.length - 1 : end);
    };
    for (const [, input, want] of probe) {
      const list: KeyValue[] = [];
      if (input !== '<empty>') {
        const object = parseJavaJson(input as string);
        for (const key of object.keys()) {
          list.push({ key, value: object.get(key) });
        }
      }
      expect(extract(qiniuSendBody('tpl', '', 1n, list)), input).toBe(extract(want as string));
    }
  });

  it('钉钉发送', async () => {
    fake.handler = respond(200, '{"errcode":0,"errmsg":"ok"}');
    const result = await client(dingTalk(), TENCENT_TIME, { uuid: () => FIXED_SERIAL_NO }).sendSms(
      1024n,
      '15601691300',
      'ignored',
      params('code', '9527', 'name', '"芋 道"'),
    );
    const got = fake.last();
    // sign 不做 URL 编码，同 Java
    expect(got.rawQuery).toBe(`access_token=${SECRET_MARKER}&timestamp=1764907506000&sign=${JAVA_VECTORS.DINGTALK_SIGN}`);
    expect([got.method, got.host, got.path]).toEqual(['POST', 'oapi.dingtalk.com', '/robot/send']);
    // Java 的请求体是 HashMap，遍历顺序为 text 在前、msgtype 在后
    expect(got.body).toBe(`{"text":{"content":${quoteJson(JAVA_VECTORS.DINGTALK_CONTENT as string)}},"msgtype":"text"}`);
    expect(got.headers['content-type']).toBe('application/json;charset=UTF-8');
    expect(describeSend(result)).toBe(`true "0" nil nil "${FIXED_SERIAL_NO}"`);
  });
});

// ========== 各渠道的响应与异常 ==========

describe('各渠道的响应与异常', () => {
  it('阿里云发送与模板的分支', async () => {
    const c = client(aliyun(), ALIYUN_TIME);
    fake.handler = respond(400, '{"Code":"isv.BUSINESS_LIMIT_CONTROL","Message":"触发限流","RequestId":"r2"}');
    expect(describeSend(await c.sendSms(1n, '1', 'T', []))).toBe('false "isv.BUSINESS_LIMIT_CONTROL" "触发限流" "r2" nil');
    expect(fake.last().rawQuery).toContain('TemplateParam=%7B%7D');

    // 重复的参数名：位置取第一次、值取最后一次
    fake.handler = respond(200, '{"Code":"OK"}');
    await c.sendSms(1n, '1', 'T', params('a', '1', 'b', '2', 'a', '3'));
    expect(fake.last().rawQuery).toContain(`TemplateParam=${percentCode('{"a":3,"b":2}')}`);

    const status = (response: string): Promise<SmsTemplateResult | null> => {
      fake.handler = respond(200, response);
      return c.getSmsTemplate('SMS_1');
    };
    for (const [code, want] of [
      ['0', '1'],
      ['1', '2'],
      ['2', '3'],
      ['"1"', '2'],
    ]) {
      const template = await status(`{"Code":"OK","TemplateCode":"SMS_1","TemplateContent":"内容","TemplateStatus":${code},"Reason":"原因"}`);
      expect(describeTemplate(template), code).toBe(`"SMS_1" "内容" ${want} "原因"`);
    }
    expect(fake.last().rawQuery).toBe('TemplateCode=SMS_1');
    expect(fake.last().headers['x-acs-action']).toBe('GetSmsTemplate');
    expect(await status('{"Code":"isv.TEMPLATE_MISSING","Message":"x"}')).toBeNull();
    expect(await errorOf(() => status('{"Code":"OK","TemplateStatus":3}'))).toBe('IllegalArgumentException: 未知审核状态(3)');
    expect(await errorOf(() => status('{"Code":"OK"}'))).toMatch(/^NullPointerException/);
    expect(await errorOf(() => status('{"Code":"OK","TemplateStatus":null}'))).toMatch(/^NullPointerException/);
    expect(describeTemplate(await status('{"Code":"OK","TemplateStatus":1,"Reason":null}'))).toBe('nil nil 2 nil');
  });

  it('阿里云签名为空时不发请求', async () => {
    for (const signature of [null, '', '  \t']) {
      const c = client({ ...aliyun(), signature }, ALIYUN_TIME);
      expect(await errorOf(() => c.sendSms(1n, '1', 'T', []))).toBe('IllegalArgumentException: 短信签名不能为空');
    }
    expect(fake.requests).toHaveLength(0);
  });

  it('腾讯云发送的分支', async () => {
    const c = client(tencent(), TENCENT_TIME);
    const send = (response: string): Promise<SmsSendResult> => {
      fake.handler = respond(200, response);
      return c.sendSms(1n, '13800000000', '100', params('k', '1.0'));
    };
    expect(describeSend(await send('{"Response":{"Error":{"Code":"AuthFailure.SignatureFailure","Message":"签名失败"},"RequestId":"r1"}}'))).toBe(
      'false "AuthFailure.SignatureFailure" "签名失败" "r1" nil',
    );
    expect(fake.last().body).toContain('"TemplateParamSet":["1.0"]');
    expect(
      describeSend(await send('{"Response":{"SendStatusSet":[{"Code":"LimitExceeded.PhoneNumberDailyLimit","Message":"超限","SerialNo":""}],"RequestId":"r1"}}')),
    ).toBe('false nil "超限" "r1" ""');
    for (const [body, kind] of [
      ['{}', 'NullPointerException'],
      ['{"Response":null}', 'NullPointerException'],
      ['{"Response":{"RequestId":"r"}}', 'NullPointerException'],
      ['{"Response":{"SendStatusSet":[]}}', 'NullPointerException'],
      ['{"Response":{"SendStatusSet":"abc"}}', 'JSONException'],
      ['{"Response":[1]}', 'ClassCastException'],
    ]) {
      expect(await errorOf(() => send(body as string)), body).toMatch(new RegExp(`^${kind}`));
    }
    // SendStatusSet 里是数字：Hutool 当成空对象，各字段都是 null
    expect(describeSend(await send('{"Response":{"SendStatusSet":[1]}}'))).toBe('false nil nil nil nil');

    // 没有 SignName 时 Hutool 不写该键
    fake.handler = respond(200, '{"Response":{"SendStatusSet":[{"Code":"Ok"}]}}');
    await client({ ...tencent(), signature: null }, TENCENT_TIME).sendSms(1n, '1', '2', []);
    expect(fake.last().body).toBe('{"PhoneNumberSet":["1"],"SmsSdkAppId":"1400000001","TemplateId":"2","TemplateParamSet":[]}');
  });

  it('腾讯云模板查询的分支', async () => {
    const c = client(tencent(), TENCENT_TIME);
    const get = (templateId: string, response: string): Promise<SmsTemplateResult | null> => {
      fake.handler = respond(200, response);
      return c.getSmsTemplate(templateId);
    };
    const set = (item: string): string => `{"Response":{"DescribeTemplateStatusSet":[${item}],"RequestId":"r"}}`;
    for (const [code, want] of [
      ['1', '1'],
      ['0', '2'],
      ['-1', '3'],
    ]) {
      const template = await get('007', set(`{"TemplateContent":"内容","StatusCode":${code},"ReviewReply":"回复"}`));
      expect(describeTemplate(template)).toBe(`"007" "内容" ${want} "回复"`);
    }
    expect(fake.last().body).toBe('{"International":0,"TemplateIdSet":[7]}');
    expect(await errorOf(() => get('1', set('{"TemplateContent":"c","StatusCode":2,"ReviewReply":"r"}')))).toBe(
      'IllegalArgumentException: 未知审核状态(2)',
    );
    for (const item of ['{"StatusCode":0,"ReviewReply":"r"}', '{"TemplateContent":"c","ReviewReply":"r"}', '{"TemplateContent":"c","StatusCode":0}', '']) {
      expect(await errorOf(() => get('1', set(item))), item).toMatch(/^NullPointerException/);
    }
    expect(await errorOf(() => get('1', '{"Response":{"Error":{"Code":"X","Message":"m"},"RequestId":"r"}}'))).toMatch(/^NullPointerException/);
    // ReviewReply 为 JSON null 时 toString 是 "null"
    expect(describeTemplate(await get('1', set('{"TemplateContent":"c","StatusCode":0,"ReviewReply":null}')))).toBe('"1" "c" 2 "null"');

    const before = fake.requests.length;
    for (const input of ['abc', '', ' 1', '2147483648', '1.5']) {
      expect(await errorOf(() => c.getSmsTemplate(input))).toBe(`NumberFormatException: For input string: "${input}"`);
    }
    expect(fake.requests).toHaveLength(before);
  });

  it('华为云的分支', async () => {
    const c = client(huawei(), ALIYUN_TIME);
    const send = (response: string): Promise<SmsSendResult> => {
      fake.handler = respond(200, response);
      return c.sendSms(9n, '13800000000', 'tpl', []);
    };
    expect(describeSend(await send('{"code":"E000510","description":"Unauthorized"}'))).toBe('false "E000510" "Unauthorized" nil nil');
    expect(fake.last().body).toBe(
      'from=8824000001&to=13800000000&templateId=tpl&templateParas=%5B%5D&statusCallback=https%3A%2F%2Fexample.com%2Fcb%3Fa%3D1&extend=9',
    );
    expect(describeSend(await send('{"code":"E200015","description":"x","result":[{"smsMsgId":"m2","status":"E200015"}]}'))).toBe(
      'false "E200015" nil nil "m2"',
    );
    for (const [body, kind] of [
      ['{"code":"000000","result":[]}', 'NullPointerException'],
      ['{"code":"000000","result":null}', 'NullPointerException'],
      ['{"code":"000000","result":"abc"}', 'JSONException'],
      ['{"code":"000000","result":{"a":1}}', 'ClassCastException'],
      ['{"code":"000000","result":[[1]]}', 'ClassCastException'],
      ['{"code":"000000","result":["{"]}', 'JSONException'],
      ['{"code":"000000","result":[null,1]}', 'NullPointerException'],
    ]) {
      expect(await errorOf(() => send(body as string)), body).toMatch(new RegExp(`^${kind}`));
    }

    // 回调地址与手机号为空时整段不写（含前面的 &）
    fake.handler = respond(200, '{"code":"000000","result":[{"smsMsgId":"m"}]}');
    await client({ ...huawei(), callbackUrl: null }, ALIYUN_TIME).sendSms(9n, '', 'tpl', []);
    expect(fake.last().body).toBe('from=8824000001&templateId=tpl&templateParas=%5B%5D&extend=9');

    // 模板查询不联网：只校验「编号 sender」
    const before = fake.requests.length;
    expect(describeTemplate(await c.getSmsTemplate('tpl8823 sender'))).toBe('"tpl8823 sender" nil 2 nil');
    for (const id of ['tpl', 'a b c', 'a  b', '', ' ']) {
      expect(await errorOf(() => c.getSmsTemplate(id)), id).toBe('IllegalArgumentException: 格式不正确，需要满足：apiTemplateId sender');
    }
    expect(await c.getSmsTemplate('a b ')).not.toBeNull();
    expect(fake.requests).toHaveLength(before);
  });

  it('七牛云的分支', async () => {
    const c = client(qiniu(), ALIYUN_TIME);
    const send = (response: string): Promise<SmsSendResult> => {
      fake.handler = respond(200, response);
      return c.sendSms(9n, '13800000000', 'tpl', params('k', '"v"'));
    };
    expect(describeSend(await send('{"error":"BadToken","message":"bad token","request_id":"rid"}'))).toBe('false "BadToken" "bad token" "rid" nil');
    expect(describeSend(await send('{"error":"","message_id":"m"}'))).toBe('true nil nil nil "m"');
    expect(describeSend(await send('{}'))).toBe('false nil nil nil nil');
    expect(describeSend(await send('{"message_id":null}'))).toBe('true nil nil nil nil');

    const get = (response: string): Promise<SmsTemplateResult | null> => {
      fake.handler = respond(200, response);
      return c.getSmsTemplate('tpl-1');
    };
    for (const [status, want] of [
      ['passed', '2'],
      ['reviewing', '1'],
      ['rejected', '3'],
    ]) {
      const template = await get(`{"id":"tpl-1","template":"t","audit_status":"${status}","reject_reason":"r"}`);
      expect(describeTemplate(template)).toBe(`"tpl-1" "t" ${want} "r"`);
    }
    // Java 的 String.format("未知审核状态(%str)", status) 在状态后多出字面量 "tr"
    expect(await errorOf(() => get('{"audit_status":"weird"}'))).toBe('IllegalArgumentException: 未知审核状态(weirdtr)');
    expect(await errorOf(() => get('{"error":"NotFound","message":"x"}'))).toMatch(/^NullPointerException/);
  });

  it('钉钉的分支', async () => {
    const c = client(dingTalk(), TENCENT_TIME, { uuid: () => FIXED_SERIAL_NO });
    const send = (response: string): Promise<SmsSendResult> => {
      fake.handler = respond(200, response);
      return c.sendSms(1n, '13800000000', 'x', []);
    };
    for (const [response, want] of [
      ['{"errcode":310000,"errmsg":"sign not match"}', 'false "310000" nil nil'],
      ['{"errcode":"0","errorMsg":"ok"}', 'true "0" "ok" nil'],
      ['{"errcode":0.0}', 'false "0.0" nil nil'],
      ['{}', 'false nil nil nil'],
      ['', 'false nil nil nil'],
      ['null', 'false nil nil nil'],
      ['{"errcode":null}', 'false nil nil nil'],
    ]) {
      expect(describeSend(await send(response as string)), response).toBe(`${want} "${FIXED_SERIAL_NO}"`);
    }
    for (const response of ['[1]', 'not json', '"x"', ' ', `<html>${SECRET_MARKER}</html>`]) {
      expect(await errorOf(() => send(response)), response).toBe(`<${NOT_JSON}>`);
    }
    // 内容里的模板参数：重复键只出现一次，值是 Java toString
    fake.handler = respond(200, '{"errcode":0}');
    await c.sendSms(7n, 'm', 'x', params('a', '1', 'b', '{"x":[1,null,"s"]}', 'a', '2.50', 'c', 'null'));
    expect(fake.last().body).toBe(
      '{"text":{"content":"【模拟短信】\\n手机号：m\\n短信日志编号：7\\n模板参数：{a=2.5, b={x=[1, null, s]}, c=null}"},"msgtype":"text"}',
    );
    expect(describeTemplate(await c.getSmsTemplate('tpl'))).toBe('"tpl" "" 2 ""');
    expect(await errorOf(() => c.parseReceiveStatus('[]'))).toBe('UnsupportedOperationException: 模拟短信客户端，暂时无需解析回调');
  });
});

// ========== 传输与响应 ==========

describe('传输与响应', () => {
  it('传输失败只给出固定文案，不带地址与底层错误', async () => {
    // 连接被拒：起一个服务拿到端口再关掉
    const closed = http.createServer();
    await new Promise<void>((resolve) => closed.listen(0, '127.0.0.1', resolve));
    const port = (closed.address() as AddressInfo).port;
    await new Promise<void>((resolve) => closed.close(() => resolve()));
    const refused = createSmsClient(dingTalk(), {
      ...options(TENCENT_TIME),
      rewriteUrl: (raw) => `http://127.0.0.1:${port}${raw.slice(raw.indexOf('/', 8))}`,
    });
    const error = await refused.sendSms(1n, '1', 'x', []).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(SmsChannelError);
    expect((error as Error).message).toBe('连接短信渠道失败');
    expect(rootCauseMessage(error)).toBe('连接短信渠道失败');

    // 超时
    const timeout = createSmsClient(dingTalk(), {
      ...options(TENCENT_TIME),
      transport: () => Promise.reject(Object.assign(new Error(`connect ETIMEDOUT 127.0.0.1 ${SECRET_MARKER}`), { code: 'ETIMEDOUT' })),
    });
    const timedOut = await timeout.sendSms(1n, '1', 'x', []).catch((caught: unknown) => caught);
    expect((timedOut as SmsChannelError).message).toBe('请求短信渠道超时');
    expect((timedOut as SmsChannelError).timeout).toBe(true);
  });

  it('非 JSON 响应与非 2xx 状态码', async () => {
    for (const p of [aliyun(), tencent(), huawei(), qiniu(), dingTalk()]) {
      const c = client(p, TENCENT_TIME);
      // 网关错误页回显请求参数：不能出现在错误里
      fake.handler = respond(502, `<html>Bad Gateway ${SECRET_MARKER}</html>`);
      expect(await errorOf(() => c.sendSms(1n, '13800000000', 'tpl', [])), p.code).toBe(`<${NOT_JSON}>`);
      if (p.code !== SmsChannelCode.DEBUG_DING_TALK) {
        fake.handler = respond(200, '');
        expect(await errorOf(() => c.sendSms(1n, '13800000000', 'tpl', [])), p.code).toBe(`<${NOT_JSON}>`);
      }
    }
    // 非 2xx 但是 JSON：与 Hutool 一样照常解析
    fake.handler = respond(500, '{"Code":"isp.RAM_PERMISSION_DENY","Message":"denied"}');
    expect(describeSend(await client(aliyun(), ALIYUN_TIME).sendSms(1n, '1', 'T', []))).toBe('false "isp.RAM_PERMISSION_DENY" "denied" nil nil');
  });

  it('不跟随重定向', async () => {
    fake.handler = (_request, response) => {
      response.writeHead(302, { Location: '/elsewhere' });
      response.end('Found');
    };
    expect(await errorOf(() => client(aliyun(), ALIYUN_TIME).sendSms(1n, '1', 'T', []))).toBe(`<${NOT_JSON}>`);
    expect(fake.requests).toHaveLength(1);
  });

  it('超过 8 MiB 的响应按读取失败', async () => {
    fake.handler = (_request, response) => {
      const chunk = 'a'.repeat(1 << 20);
      for (let i = 0; i < 9; i++) {
        response.write(chunk);
      }
      response.end();
    };
    expect(await errorOf(() => client(aliyun(), ALIYUN_TIME).sendSms(1n, '1', 'T', []))).toBe('<读取短信渠道响应失败>');
  });
});

// ========== createSmsClient ==========

describe('createSmsClient', () => {
  it('参数断言与 Java 一致', () => {
    const cases: Array<[string, string | null, string | null, string]> = [
      ['OTHER', 'k', 's', '渠道类型(null) 为空'],
      ['', 'k', 's', '渠道类型(null) 为空'],
      ['aliyun', 'k', 's', '渠道类型(null) 为空'],
      [SmsChannelCode.ALIYUN, null, 's', 'apiKey 不能为空'],
      [SmsChannelCode.ALIYUN, '', 's', 'apiKey 不能为空'],
      [SmsChannelCode.ALIYUN, 'k', null, 'apiSecret 不能为空'],
      [SmsChannelCode.ALIYUN, null, null, 'apiKey 不能为空'],
      [SmsChannelCode.QINIU, 'k', '', 'apiSecret 不能为空'],
      [SmsChannelCode.DEBUG_DING_TALK, null, 's', 'apiKey 不能为空'],
      [SmsChannelCode.TENCENT, null, null, 'apiSecret 不能为空'],
      [SmsChannelCode.TENCENT, null, 's', 'apiKey 不能为空'],
      [SmsChannelCode.TENCENT, 'id', 's', '腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]'],
      [SmsChannelCode.TENCENT, 'a b c', 's', '腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]'],
      [SmsChannelCode.TENCENT, 'a  b', 's', '腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]'],
      [SmsChannelCode.HUAWEI, null, 's', 'apiKey 不能为空'],
      [SmsChannelCode.HUAWEI, 'a b', null, 'apiSecret 不能为空'],
      [SmsChannelCode.HUAWEI, 'ak', 's', '华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]'],
      [SmsChannelCode.HUAWEI, 'a b c', 's', '华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]'],
    ];
    for (const [code, key, secret, message] of cases) {
      expect(() => createSmsClient(props(code, key, secret), { wallClock: WALL_CLOCK }), `${code} ${key} ${secret}`).toThrow(
        `IllegalArgumentException: ${message}`,
      );
    }
    for (const code of [SmsChannelCode.ALIYUN, SmsChannelCode.QINIU, SmsChannelCode.DEBUG_DING_TALK]) {
      expect(createSmsClient(props(code, 'k', 's'), { wallClock: WALL_CLOCK })).toBeDefined();
    }
  });

  it('腾讯云、华为云按原值最后一个空格拆分 apiKey', () => {
    for (const [key, first, second] of [
      ['id app', 'id', 'app'],
      [' id app', ' id', 'app'],
      ['id app ', 'id app', ''],
    ]) {
      for (const code of [SmsChannelCode.TENCENT, SmsChannelCode.HUAWEI]) {
        expect(combinedKeyParts(createSmsClient(props(code, key as string, 's'), { wallClock: WALL_CLOCK })), `${code} ${key}`).toEqual([first, second]);
      }
    }
  });
});

// ========== 回调 ==========

function parseReceive(c: SmsClient, body: string): string[] {
  return c.parseReceiveStatus(body).map(describeReceive);
}

describe('回调解析', () => {
  it('阿里云', async () => {
    const c = client(aliyun(), ALIYUN_TIME);
    const got = parseReceive(
      c,
      '[{"send_time":"2026-12-05 04:05:06","report_time":"2026-12-05 04:05:08","success":true,"err_msg":"用户接收成功","err_code":"DELIVERED","phone_number":"15601691300","sms_size":"1","biz_id":"b1","out_id":"1024"},' +
        '{"report_time":"2026-12-05T04:05:09","success":"false","err_code":"MOBILE_NOT_ON_SERVICE","phone_number":"2","biz_id":"b2","out_id":9007199254740993},' +
        '{"report_time":"bad","success":"yes","out_id":"x"},{"success":null,"out_id":null},{}, null]',
    );
    expect(got).toEqual([
      'true "DELIVERED" "用户接收成功" "15601691300" 2026-12-05T04:05:08 "b1" 1024',
      'false "MOBILE_NOT_ON_SERVICE" nil "2" 2026-12-05T04:05:09 "b2" 9007199254740993',
      'true nil nil nil nil nil nil',
      'nil nil nil nil nil nil nil',
      'nil nil nil nil nil nil nil',
    ]);
    expect(parseReceive(c, '[]')).toEqual([]);
    for (const [body, kind] of [
      ['', 'JSONException'],
      ['{}', 'JSONException'],
      ['abc', 'JSONException'],
      ['[', 'JSONException'],
      ['null', 'JSONException'],
      ['[1]', 'ClassCastException'],
      ['["x"]', 'ClassCastException'],
      ['[[]]', 'ClassCastException'],
    ]) {
      expect(await errorOf(() => c.parseReceiveStatus(body as string)), body).toMatch(new RegExp(`^${kind}`));
    }
  });

  it('腾讯云', () => {
    const c = client(tencent(), TENCENT_TIME);
    expect(
      parseReceive(
        c,
        '[{"user_receive_time":"2026-12-05 04:05:08","nationcode":"86","mobile":"15601691300","report_status":"SUCCESS","errmsg":"DELIVRD","description":"用户短信送达成功","sid":"s1"},' +
          '{"user_receive_time":"2026-12-05 04:05:09","mobile":"2","report_status":"FAIL","errmsg":"MK:0001","description":"失败","sid":"s2"},{}]',
      ),
    ).toEqual([
      'true "DELIVRD" "用户短信送达成功" "15601691300" 2026-12-05T04:05:08 "s1" nil',
      'false "MK:0001" "失败" "2" 2026-12-05T04:05:09 "s2" nil',
      'false nil nil nil nil nil nil',
    ]);
    for (const body of ['', '{"a":1}', 'not json', '[1]']) {
      expect(() => c.parseReceiveStatus(body), body).toThrow(SmsJavaError);
    }
  });

  it('华为云', async () => {
    const c = client(huawei(), ALIYUN_TIME);
    expect(parseReceive(c, 'status=DELIVRD&statusDesc=ok&to=%2B8615601691300&smsMsgId=m1&updateTime=2026-12-05T04%3A05%3A06Z&extend=1024')).toEqual([
      'true "DELIVRD" "ok" "+8615601691300" 2026-12-05T04:05:06 "m1" 1024',
    ]);
    // 带偏移的时间换成 UTC 墙上时间；状态不是 DELIVRD 时 success 为 false（不是 null）
    expect(parseReceive(c, 'status=UNDELIV&updateTime=2026-12-05T12%3A05%3A06%2B08%3A00&extend=-5')).toEqual([
      'false "UNDELIV" nil nil 2026-12-05T04:05:06 nil -5',
    ]);
    for (const [body, want] of [
      ['status=DELIVRD&extend=1', 'NullPointerException: text'],
      ['status=DELIVRD&updateTime=2026-12-05T04%3A05%3A06Z', 'NumberFormatException: Cannot parse null string'],
      ['updateTime=2026-12-05T04%3A05%3A06Z&extend=abc', 'NumberFormatException: For input string: "abc"'],
      ['updateTime=2026-12-05T04%3A05%3A06Z&extend=9223372036854775808', 'NumberFormatException: For input string: "9223372036854775808"'],
      ['updateTime=2026-12-05+04%3A05%3A06Z&extend=1', 'DateTimeParseException'],
      ['updateTime=2026-12-05T04%3A05%3A06&extend=1', 'DateTimeParseException'],
      ['updateTime=&extend=1', 'DateTimeParseException'],
      ['', 'NullPointerException: text'],
      ['updateTime=2026-12-05T04:05:06Z&updateTime=bad&extend=1', 'DateTimeParseException'],
      ['updateTime=2026-12-05T04:05:06Z&extend=1&extend=2x', 'NumberFormatException'],
      ['https://example.com/cb', 'NullPointerException: text'],
    ]) {
      expect((await errorOf(() => c.parseReceiveStatus(body as string))).startsWith(want as string), body).toBe(true);
    }
    // 最后一个同名参数生效
    expect(parseReceive(c, 'updateTime=bad&updateTime=2026-12-05T04:05:06Z&extend=1&extend=2')).toEqual([
      'false nil nil nil 2026-12-05T04:05:06 nil 2',
    ]);
  });

  it('七牛云', async () => {
    const c = client(qiniu(), ALIYUN_TIME);
    expect(
      parseReceive(
        c,
        '{"items":[{"status":"DELIVRD","mobile":"15601691300","delivrd_at":1764907508,"message_id":"m1","seq":"1024","extra":1},' +
          '{"status":"REJECTD","mobile":"2","delivrd_at":"1764907509","message_id":"m2","seq":7}]}',
      ),
    ).toEqual([
      'true nil "DELIVRD" "15601691300" 2025-12-05T12:05:08 "m1" 1024',
      'false nil "REJECTD" "2" 2025-12-05T12:05:09 "m2" 7',
    ]);
    for (const body of ['{}', '{"items":null}', '{"items":[]}']) {
      expect(parseReceive(c, body), body).toEqual([]);
    }
    for (const [body, kind] of [
      ['', 'JSONException'],
      ['[]', 'JSONException'],
      ['abc', 'JSONException'],
      ['{"items":5}', 'JSONException'],
      ['{"items":{"a":1}}', 'ClassCastException'],
      ['{"items":"abc"}', 'JSONException'],
      ['{"items":[1]}', 'ClassCastException'],
      ['{"items":[null]}', 'ClassCastException'],
      ['{"items":[{"status":"DELIVRD"}]}', 'NullPointerException'],
      ['{"items":[{"delivrd_at":"x"}]}', 'NullPointerException'],
      ['{"items":[{"delivrd_at":9e18}]}', 'DateTimeException'],
    ]) {
      expect(await errorOf(() => c.parseReceiveStatus(body as string)), body).toMatch(new RegExp(`^${kind}`));
    }
    // items 是 JSON 数组文本时按数组解析（Hutool getJSONArray 的行为）
    expect(parseReceive(c, '{"items":"[{\\"status\\":\\"DELIVRD\\",\\"delivrd_at\\":1764907508}]"}')).toHaveLength(1);
  });
});
