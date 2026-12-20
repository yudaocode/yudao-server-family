// 小程序订阅消息的单元测试：微信请求发到本机假服务器（baseOverride，同时覆盖 nodeTransport 的 Host 头），Redis 与数据库用内存替身。
// 期望值取自 wx-java 4.8.6-20261108.214338 与 Java SocialClientApiImpl、SocialClientServiceImpl 的源码，没有连过真实微信。
import 'reflect-metadata';

import http from 'node:http';
import type { AddressInfo } from 'node:net';

import { afterEach, describe, expect, it, vi } from 'vitest';
import type { DataSource } from 'typeorm';

import { type ServiceException, SystemError } from '../../framework/common/exception/service-exception.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import type { RedisClient } from '../../framework/redis/redis.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { JsonNumber } from '../../framework/web/json/json-decode.js';
import { registeredRoutes } from '../../framework/web/route.js';
import type { WebContext } from '../../framework/web/web-context.js';
import { SocialClientSubscribeController } from './social-client-subscribe.controller.js';
import { adaptRedis, resetValue, type SubscribeMessage, subscribeMessageJson, WxaClient, WxaError } from './social-wxa.client.js';
import { SocialWxaSubscribeMessageSendReqDTO, toMessageMap } from './social-wxa.dto.js';
import type { SocialWxaRepository } from './social-wxa.repository.js';
import {
  SocialWxaService,
  templateCacheKey,
  type WxaOptions,
  wxaOptionsFromEnv,
} from './social-wxa.service.js';
import type { SocialClientRow, SocialRepository, SocialUserRow } from './social.repository.js';

// ---------- 假微信服务器 ----------

interface Rec {
  method: string;
  path: string;
  query: URLSearchParams;
  host: string;
  contentType: string;
  body: string;
}

interface Reply {
  status?: number;
  /** 对象按 JSON 输出，字符串原样输出。 */
  body: unknown;
}

const servers: http.Server[] = [];

async function startFake(handler: (rec: Rec, index: number) => Reply): Promise<{ base: string; requests: Rec[] }> {
  const requests: Rec[] = [];
  const server = http.createServer((req, res) => {
    const chunks: Buffer[] = [];
    req.on('data', (chunk: Buffer) => chunks.push(chunk));
    req.on('end', () => {
      const url = new URL(req.url ?? '/', 'http://fake');
      const rec: Rec = {
        method: req.method ?? '',
        path: url.pathname,
        query: url.searchParams,
        host: req.headers.host ?? '',
        contentType: req.headers['content-type'] ?? '',
        body: Buffer.concat(chunks).toString('utf8'),
      };
      requests.push(rec);
      const reply = handler(rec, requests.length - 1);
      res.statusCode = reply.status ?? 200;
      res.end(typeof reply.body === 'string' ? reply.body : JSON.stringify(reply.body));
    });
  });
  servers.push(server);
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  return { base: `http://127.0.0.1:${(server.address() as AddressInfo).port}`, requests };
}

afterEach(async () => {
  await Promise.all(servers.splice(0).map((server) => new Promise<void>((resolve) => server.close(() => resolve()))));
});

// ---------- 内存 Redis（node-redis 的调用形状，带可拨动的时钟） ----------

class FakeRedis {
  now = 1_000_000;
  readonly data = new Map<string, { value: string; expireAt: number | null }>();

  private live(key: string): { value: string; expireAt: number | null } | undefined {
    const entry = this.data.get(key);
    if (entry !== undefined && entry.expireAt !== null && entry.expireAt <= this.now) {
      this.data.delete(key);
      return undefined;
    }
    return entry;
  }

  get(key: string): Promise<string | null> {
    return Promise.resolve(this.live(key)?.value ?? null);
  }

  ttl(key: string): Promise<number> {
    const entry = this.live(key);
    if (entry === undefined) {
      return Promise.resolve(-2);
    }
    return Promise.resolve(entry.expireAt === null ? -1 : Math.floor((entry.expireAt - this.now) / 1000));
  }

  set(key: string, value: string, options?: { expiration?: { type: string; value: number } }): Promise<string> {
    const seconds = options?.expiration?.value;
    this.data.set(key, { value, expireAt: seconds === undefined ? null : this.now + seconds * 1000 });
    return Promise.resolve('OK');
  }

  del(key: string): Promise<number> {
    return Promise.resolve(this.data.delete(key) ? 1 : 0);
  }

  advance(seconds: number): void {
    this.now += seconds * 1000;
  }

  asClient(): RedisClient {
    return this as unknown as RedisClient;
  }
}

const APP = { appid: 'wxapp1', secret: 'sec1' };

function tokenReply(token: string, expiresIn = 7200): Reply {
  return { body: { access_token: token, expires_in: expiresIn } };
}

function client(redis: FakeRedis, base: string, extra: { sleep?: (ms: number) => Promise<void> } = {}): WxaClient {
  return new WxaClient({ redis: adaptRedis(redis.asClient()), keyPrefix: 'wa', baseOverride: base, ...extra });
}

const TEMPLATES = [
  { priTmplId: 'tmpl-a', title: '订单发货通知', content: 'c1', example: 'e1', type: 2 },
  { priTmplId: 'tmpl-b', title: '积分变动提醒', content: 'c2', example: 'e2', type: 2 },
];

describe('access_token', () => {
  it('取令牌的请求与缓存：键、过期时间与提前量', async () => {
    const redis = new FakeRedis();
    const fake = await startFake((rec) => (rec.path === '/cgi-bin/token' ? tokenReply('T1') : { body: { errcode: 0, errmsg: 'ok', data: TEMPLATES } }));
    const wxa = client(redis, fake.base);

    const list = await wxa.getTemplateList(APP);
    expect(list).toEqual(TEMPLATES);

    const [token, templates] = fake.requests;
    expect(token?.method).toBe('GET');
    expect(token?.path).toBe('/cgi-bin/token');
    expect(Object.fromEntries(token?.query ?? [])).toEqual({ grant_type: 'client_credential', appid: 'wxapp1', secret: 'sec1' });
    expect(token?.host).toBe('api.weixin.qq.com');
    expect(templates?.path).toBe('/wxaapi/newtmpl/gettemplate');
    expect(templates?.query.get('access_token')).toBe('T1');
    expect(templates?.host).toBe('api.weixin.qq.com');
    // 键 {前缀}:access_token:{appid}，过期时间 expires_in - 200 秒
    expect(redis.data.get('wa:access_token:wxapp1')).toEqual({ value: 'T1', expireAt: redis.now + 7000 * 1000 });
  });

  it('缓存有效时不再请求，剩余不足 2 秒时重新请求', async () => {
    const redis = new FakeRedis();
    let issued = 0;
    const fake = await startFake((rec) => (rec.path === '/cgi-bin/token' ? tokenReply(`T${++issued}`) : { body: { errcode: 0, data: [] } }));
    const wxa = client(redis, fake.base);

    await wxa.getTemplateList(APP);
    await wxa.getTemplateList(APP);
    expect(fake.requests.filter((rec) => rec.path === '/cgi-bin/token')).toHaveLength(1);

    redis.advance(6998); // 剩余 2 秒，仍有效
    await wxa.getTemplateList(APP);
    expect(issued).toBe(1);

    redis.advance(1); // 剩余 1 秒，视为过期
    await wxa.getTemplateList(APP);
    expect(issued).toBe(2);
    expect(fake.requests.at(-1)?.query.get('access_token')).toBe('T2');
  });

  it('并发请求合并成一次取令牌', async () => {
    const redis = new FakeRedis();
    const fake = await startFake((rec) => (rec.path === '/cgi-bin/token' ? tokenReply('T1') : { body: { errcode: 0, data: [] } }));
    const wxa = client(redis, fake.base);
    await Promise.all([wxa.getTemplateList(APP), wxa.getTemplateList(APP), wxa.getTemplateList(APP)]);
    expect(fake.requests.filter((rec) => rec.path === '/cgi-bin/token')).toHaveLength(1);
  });

  it('取令牌返回 errcode 时抛 WxaError，不缓存', async () => {
    const redis = new FakeRedis();
    const fake = await startFake(() => ({ body: { errcode: 40013, errmsg: 'invalid appid' } }));
    await expect(client(redis, fake.base).getTemplateList(APP)).rejects.toMatchObject({ name: 'WxaError', errcode: 40013, errmsg: 'invalid appid' });
    expect(redis.data.size).toBe(0);
  });

  it('应用编号为空时不发请求，按 41002 处理', async () => {
    const redis = new FakeRedis();
    const fake = await startFake(() => tokenReply('T'));
    await expect(client(redis, fake.base).getTemplateList({ appid: '', secret: '' })).rejects.toMatchObject({ errcode: 41002 });
    expect(fake.requests).toHaveLength(0);
  });

  it('expires_in 不大于 200 时本次使用、不写缓存', async () => {
    const redis = new FakeRedis();
    const fake = await startFake((rec) => (rec.path === '/cgi-bin/token' ? tokenReply('T1', 100) : { body: { errcode: 0, data: [] } }));
    await client(redis, fake.base).getTemplateList(APP);
    expect(redis.data.size).toBe(0);
    expect(fake.requests.at(-1)?.query.get('access_token')).toBe('T1');
  });
});

describe('令牌失效与系统繁忙的重试', () => {
  it.each([40001, 40014, 42001])('errcode %i：清掉令牌、换新令牌重试一次', async (errcode) => {
    const redis = new FakeRedis();
    let tokens = 0;
    let sends = 0;
    const fake = await startFake((rec) => {
      if (rec.path === '/cgi-bin/token') {
        return tokenReply(`T${++tokens}`);
      }
      return ++sends === 1 ? { body: { errcode, errmsg: 'invalid credential' } } : { body: { errcode: 0, errmsg: 'ok' } };
    });
    const message: SubscribeMessage = { toUser: 'o1', templateId: 't', page: null, miniprogramState: 'formal', lang: 'zh_CN', data: null };

    await client(redis, fake.base).sendSubscribeMessage(APP, message);

    const sendsSeen = fake.requests.filter((rec) => rec.path === '/cgi-bin/message/subscribe/send');
    expect(sendsSeen.map((rec) => rec.query.get('access_token'))).toEqual(['T1', 'T2']);
    expect(tokens).toBe(2);
    expect(redis.data.get('wa:access_token:wxapp1')?.value).toBe('T2');
  });

  it('重试后仍失效：只重试一次，抛出 errcode', async () => {
    const redis = new FakeRedis();
    let tokens = 0;
    const fake = await startFake((rec) => (rec.path === '/cgi-bin/token' ? tokenReply(`T${++tokens}`) : { body: { errcode: 42001, errmsg: 'expired' } }));
    const message: SubscribeMessage = { toUser: 'o1', templateId: 't', page: null, miniprogramState: 'formal', lang: 'zh_CN', data: null };
    await expect(client(redis, fake.base).sendSubscribeMessage(APP, message)).rejects.toMatchObject({ errcode: 42001 });
    expect(fake.requests.filter((rec) => rec.path === '/cgi-bin/message/subscribe/send')).toHaveLength(2);
    expect(tokens).toBe(2);
  });

  it('缓存里的令牌已被别的请求换掉时不清掉新令牌', async () => {
    const redis = new FakeRedis();
    let sends = 0;
    const fake = await startFake((rec) => {
      if (rec.path === '/cgi-bin/token') {
        return tokenReply('T1');
      }
      if (++sends === 1) {
        // 本次请求失败前，别的请求已把缓存换成新令牌
        void redis.set('wa:access_token:wxapp1', 'T-other', { expiration: { type: 'EX', value: 7000 } });
        return { body: { errcode: 40001 } };
      }
      return { body: { errcode: 0 } };
    });
    const message: SubscribeMessage = { toUser: 'o1', templateId: 't', page: null, miniprogramState: 'formal', lang: 'zh_CN', data: null };
    await client(redis, fake.base).sendSubscribeMessage(APP, message);
    const sendsSeen = fake.requests.filter((rec) => rec.path === '/cgi-bin/message/subscribe/send');
    expect(sendsSeen.map((rec) => rec.query.get('access_token'))).toEqual(['T1', 'T-other']);
    expect(redis.data.get('wa:access_token:wxapp1')?.value).toBe('T-other');
  });

  it('errcode -1：按 1、2、4、8、16 秒退避，共 6 次请求，之后报超出重试次数', async () => {
    const redis = new FakeRedis();
    const slept: number[] = [];
    const fake = await startFake((rec) => (rec.path === '/cgi-bin/token' ? tokenReply('T1') : { body: { errcode: -1, errmsg: 'system error' } }));
    const wxa = client(redis, fake.base, { sleep: (ms) => Promise.resolve(void slept.push(ms)) });
    const error = await wxa.getTemplateList(APP).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(WxaError);
    expect(error).toMatchObject({ errcode: -1, errmsg: '微信服务端异常，超出重试次数！' });
    expect(slept).toEqual([1000, 2000, 4000, 8000, 16000]);
    expect(fake.requests.filter((rec) => rec.path === '/wxaapi/newtmpl/gettemplate')).toHaveLength(6);
  });

  it('errcode -1 之后成功', async () => {
    const redis = new FakeRedis();
    const slept: number[] = [];
    let calls = 0;
    const fake = await startFake((rec) => {
      if (rec.path === '/cgi-bin/token') {
        return tokenReply('T1');
      }
      return ++calls < 3 ? { body: { errcode: -1 } } : { body: { errcode: 0, data: TEMPLATES } };
    });
    const wxa = client(redis, fake.base, { sleep: (ms) => Promise.resolve(void slept.push(ms)) });
    expect(await wxa.getTemplateList(APP)).toHaveLength(2);
    expect(slept).toEqual([1000, 2000]);
  });
});

describe('微信响应异常按系统异常处理', () => {
  const message: SubscribeMessage = { toUser: 'o1', templateId: 't', page: null, miniprogramState: 'formal', lang: 'zh_CN', data: null };

  it('HTTP 非 2xx、空响应、非 JSON 对象', async () => {
    for (const reply of [{ status: 502, body: '{"errcode":0}' }, { body: '' }, { body: '<html>bad</html>' }, { body: '[]' }]) {
      const fake = await startFake(() => reply);
      await expect(client(new FakeRedis(), fake.base).getTemplateList(APP)).rejects.toBeInstanceOf(SystemError);
    }
  });

  it('网络不通', async () => {
    await expect(client(new FakeRedis(), 'http://127.0.0.1:1').getTemplateList(APP)).rejects.toBeInstanceOf(SystemError);
  });

  it('模板列表缺少 data、发送响应缺少 errcode', async () => {
    const redis = new FakeRedis();
    const noData = await startFake((rec) => (rec.path === '/cgi-bin/token' ? tokenReply('T') : { body: { errcode: 0 } }));
    await expect(client(redis, noData.base).getTemplateList(APP)).rejects.toBeInstanceOf(SystemError);
    const noErrcode = await startFake((rec) => (rec.path === '/cgi-bin/token' ? tokenReply('T') : { body: {} }));
    await expect(client(redis, noErrcode.base).sendSubscribeMessage(APP, message)).rejects.toBeInstanceOf(SystemError);
  });
});

// ---------- 服务 ----------

function clientRow(overrides: Partial<SocialClientRow>): SocialClientRow {
  return {
    id: 1n,
    name: 'mini',
    socialType: 34,
    userType: 1,
    clientId: 'wxdb',
    clientSecret: 'secdb',
    agentId: null,
    publicKey: null,
    status: 0,
    createTime: new Date(0),
    ...overrides,
  };
}

interface Harness {
  service: SocialWxaService;
  redis: FakeRedis;
  fake: { base: string; requests: Rec[] };
  clientCalls: Array<{ userType: number; socialType: number }>;
  sends: () => Rec[];
  templateRequests: () => Rec[];
}

const OPTIONS: WxaOptions = { defaultAppid: 'wxdefault', defaultSecret: 'secdefault', miniprogramState: 'formal' };
const TS = TenantScope.of(1n);

async function harness(options: {
  handler?: (rec: Rec, index: number) => Reply;
  dbClient?: SocialClientRow | null;
  openid?: string | null;
  bind?: bigint | null;
  wxaOptions?: WxaOptions;
}): Promise<Harness> {
  const redis = new FakeRedis();
  const fake = await startFake(
    options.handler ??
      ((rec) => {
        if (rec.path === '/cgi-bin/token') {
          return tokenReply('T1');
        }
        if (rec.path === '/wxaapi/newtmpl/gettemplate') {
          return { body: { errcode: 0, errmsg: 'ok', data: TEMPLATES } };
        }
        return { body: { errcode: 0, errmsg: 'ok' } };
      }),
  );
  const clientCalls: Harness['clientCalls'] = [];
  const repository = {
    selectOneClient: (_manager: unknown, _ts: unknown, _clock: unknown, userType: number, socialType: number) => {
      clientCalls.push({ userType, socialType });
      return Promise.resolve(options.dbClient ?? null);
    },
    selectUserById: () =>
      Promise.resolve(options.openid === undefined ? ({ openid: 'openid-1' } as SocialUserRow) : options.openid === null ? null : ({ openid: options.openid } as SocialUserRow)),
  } as unknown as SocialRepository;
  const wxaRepository = {
    selectOneBindSocialUserId: () => Promise.resolve(options.bind === undefined ? 77n : options.bind),
  } as unknown as SocialWxaRepository;
  const service = new SocialWxaService(
    { manager: {} } as unknown as DataSource,
    repository,
    wxaRepository,
    {} as ZoneClock,
    redis.asClient(),
    client(redis, fake.base),
    options.wxaOptions ?? OPTIONS,
  );
  return {
    service,
    redis,
    fake,
    clientCalls,
    sends: () => fake.requests.filter((rec) => rec.path === '/cgi-bin/message/subscribe/send'),
    templateRequests: () => fake.requests.filter((rec) => rec.path === '/wxaapi/newtmpl/gettemplate'),
  };
}

function request(overrides: Partial<Parameters<SocialWxaService['sendWxaSubscribeMessage']>[1]> = {}): Parameters<SocialWxaService['sendWxaSubscribeMessage']>[1] {
  return {
    userId: 9n,
    userType: 1,
    templateTitle: '订单发货通知',
    page: 'pages/order?id=1',
    messages: new Map([
      ['thing1', '你的订单已发货'],
      ['character_string2', 'SF123456'],
    ]),
    ...overrides,
  };
}

async function failure(promise: Promise<unknown>): Promise<ServiceException> {
  return (await promise.then(
    () => {
      throw new Error('期望抛出异常');
    },
    (error: unknown) => error,
  )) as ServiceException;
}

describe('模板列表缓存', () => {
  it('缓存键带租户与用户类型，一小时过期；第二次不再请求微信', async () => {
    const h = await harness({});
    expect(await h.service.getSubscribeTemplateList(TS, 1)).toEqual(TEMPLATES);
    expect(await h.service.getSubscribeTemplateList(TS, 1)).toEqual(TEMPLATES);
    expect(h.templateRequests()).toHaveLength(1);
    const entry = h.redis.data.get('wxa_subscribe_template:1:1');
    expect(JSON.parse(entry?.value ?? 'null')).toEqual(TEMPLATES);
    expect(entry?.expireAt).toBe(h.redis.now + 3600 * 1000);
    // 过期后重新请求
    h.redis.advance(3601);
    await h.service.getSubscribeTemplateList(TS, 1);
    expect(h.templateRequests()).toHaveLength(2);
  });

  it('用户类型、租户各自独立；空列表也缓存', async () => {
    const h = await harness({
      handler: (rec) => (rec.path === '/cgi-bin/token' ? tokenReply('T1') : { body: { errcode: 0, data: [] } }),
    });
    expect(await h.service.getSubscribeTemplateList(TS, 1)).toEqual([]);
    expect(await h.service.getSubscribeTemplateList(TS, 1)).toEqual([]);
    expect(h.templateRequests()).toHaveLength(1);
    await h.service.getSubscribeTemplateList(TS, 2);
    await h.service.getSubscribeTemplateList(TenantScope.of(2n), 1);
    expect(h.templateRequests()).toHaveLength(3);
    expect([...h.redis.data.keys()].filter((key) => key.startsWith('wxa_')).sort()).toEqual([
      'wxa_subscribe_template:1:1',
      'wxa_subscribe_template:1:2',
      'wxa_subscribe_template:2:1',
    ]);
  });

  it('缓存键：忽略租户时没有租户后缀', () => {
    expect(templateCacheKey(TenantScope.ignore('测试'), 2)).toBe('wxa_subscribe_template:2');
    expect(templateCacheKey(TS, 2)).toBe('wxa_subscribe_template:1:2');
  });

  it('缓存内容损坏时重新获取', async () => {
    const h = await harness({});
    await h.redis.set('wxa_subscribe_template:1:1', 'not json', { expiration: { type: 'EX', value: 60 } });
    expect(await h.service.getSubscribeTemplateList(TS, 1)).toEqual(TEMPLATES);
    expect(h.templateRequests()).toHaveLength(1);
  });

  it('用户类型为 null：缓存键为空，系统异常', async () => {
    const h = await harness({});
    await expect(h.service.getSubscribeTemplateList(TS, null)).rejects.toBeInstanceOf(SystemError);
    expect(h.fake.requests).toHaveLength(0);
  });

  it('微信报错：1_002_018_202「获得小程序订阅消息模版失败」，不缓存', async () => {
    const h = await harness({
      handler: (rec) => (rec.path === '/cgi-bin/token' ? tokenReply('T1') : { body: { errcode: 40003, errmsg: 'invalid openid' } }),
    });
    const error = await failure(h.service.getSubscribeTemplateList(TS, 1));
    expect({ code: error.code, message: error.message }).toEqual({ code: 1_002_018_202, message: '获得小程序订阅消息模版失败' });
    expect([...h.redis.data.keys()].some((key) => key.startsWith('wxa_'))).toBe(false);
  });

  it('取令牌失败同样报 1_002_018_202', async () => {
    const h = await harness({ handler: () => ({ body: { errcode: 40013, errmsg: 'invalid appid' } }) });
    const error = await failure(h.service.getSubscribeTemplateList(TS, 1));
    expect(error.code).toBe(1_002_018_202);
  });
});

describe('发送订阅消息', () => {
  it('按标题找到模板：用模板编号、用户 openid 与参数发送', async () => {
    const h = await harness({});
    await h.service.sendWxaSubscribeMessage(TS, request());

    const [send] = h.sends();
    expect(h.sends()).toHaveLength(1);
    expect(send?.method).toBe('POST');
    expect(send?.query.get('access_token')).toBe('T1');
    expect(send?.contentType).toBe('application/json; charset=UTF-8');
    expect(JSON.parse(send?.body ?? '{}')).toEqual({
      touser: 'openid-1',
      template_id: 'tmpl-a',
      page: 'pages/order?id=1',
      miniprogram_state: 'formal',
      lang: 'zh_CN',
      data: { thing1: { value: '你的订单已发货' }, character_string2: { value: 'SF123456' } },
    });
    // 第二个标题取第二个模板
    await h.service.sendWxaSubscribeMessage(TS, request({ templateTitle: '积分变动提醒', page: null, messages: null }));
    expect(JSON.parse(h.sends()[1]?.body ?? '{}')).toEqual({
      touser: 'openid-1',
      template_id: 'tmpl-b',
      miniprogram_state: 'formal',
      lang: 'zh_CN',
      data: {},
    });
  });

  it('跳转版本取配置', async () => {
    const h = await harness({ wxaOptions: { ...OPTIONS, miniprogramState: 'trial' } });
    await h.service.sendWxaSubscribeMessage(TS, request());
    expect(JSON.parse(h.sends()[0]?.body ?? '{}').miniprogram_state).toBe('trial');
  });

  it('值为 null 的参数跳过，其余按 wx-java 的规则裁剪', async () => {
    const h = await harness({});
    await h.service.sendWxaSubscribeMessage(
      TS,
      request({
        messages: new Map<string, string | null>([
          ['thing1', '一二三四五六七八九十一二三四五六七八九十一二三'],
          ['thing2', null],
          ['number3', 'ab12.5c'],
          ['phrase4', '  '],
        ]),
      }),
    );
    expect(JSON.parse(h.sends()[0]?.body ?? '{}').data).toEqual({
      thing1: { value: '一二三四五六七八九十一二三四五六七...' },
      number3: { value: '12.5' },
      phrase4: { value: '-' },
    });
  });

  it('找不到模板：不发送、不报错', async () => {
    const h = await harness({});
    await expect(h.service.sendWxaSubscribeMessage(TS, request({ templateTitle: '不存在的模板' }))).resolves.toBeUndefined();
    await expect(h.service.sendWxaSubscribeMessage(TS, request({ templateTitle: null }))).resolves.toBeUndefined();
    expect(h.sends()).toHaveLength(0);
  });

  it('模板列表为空：不发送、不报错', async () => {
    const h = await harness({ handler: (rec) => (rec.path === '/cgi-bin/token' ? tokenReply('T1') : { body: { errcode: 0, data: [] } }) });
    await expect(h.service.sendWxaSubscribeMessage(TS, request())).resolves.toBeUndefined();
    expect(h.sends()).toHaveLength(0);
  });

  it.each<[string, Parameters<typeof harness>[0], Parameters<typeof request>[0]]>([
    ['没有绑定', { bind: null }, {}],
    ['用户编号为空', {}, { userId: null }],
    ['openid 为空串', { openid: '' }, {}],
    ['openid 只有空白', { openid: ' \t ' }, {}],
  ])('openid 缺失（%s）：不发送、不报错', async (_name, options, overrides) => {
    const h = await harness(options);
    await expect(h.service.sendWxaSubscribeMessage(TS, request(overrides))).resolves.toBeUndefined();
    expect(h.sends()).toHaveLength(0);
  });

  it('有绑定而社交用户不存在：系统异常（Java Assert）', async () => {
    const h = await harness({ openid: null });
    await expect(h.service.sendWxaSubscribeMessage(TS, request())).rejects.toBeInstanceOf(SystemError);
    expect(h.sends()).toHaveLength(0);
  });

  it('微信返回 errcode：1_002_018_203「发送小程序订阅消息失败」', async () => {
    const h = await harness({
      handler: (rec) => {
        if (rec.path === '/cgi-bin/token') {
          return tokenReply('T1');
        }
        if (rec.path === '/wxaapi/newtmpl/gettemplate') {
          return { body: { errcode: 0, data: TEMPLATES } };
        }
        return { body: { errcode: 43101, errmsg: 'user refuse to accept the msg' } };
      },
    });
    const error = await failure(h.service.sendWxaSubscribeMessage(TS, request()));
    expect({ code: error.code, message: error.message }).toEqual({ code: 1_002_018_203, message: '发送小程序订阅消息失败' });
    expect(h.sends()).toHaveLength(1);
  });

  it('令牌失效：换令牌重试一次后成功，调用方无感', async () => {
    let tokens = 0;
    let sends = 0;
    const h = await harness({
      handler: (rec) => {
        if (rec.path === '/cgi-bin/token') {
          return tokenReply(`T${++tokens}`);
        }
        if (rec.path === '/wxaapi/newtmpl/gettemplate') {
          return { body: { errcode: 0, data: TEMPLATES } };
        }
        return ++sends === 1 ? { body: { errcode: 40001, errmsg: 'invalid credential' } } : { body: { errcode: 0 } };
      },
    });
    await h.service.sendWxaSubscribeMessage(TS, request());
    expect(h.sends().map((rec) => rec.query.get('access_token'))).toEqual(['T1', 'T2']);
  });

  it('用户类型为 null：系统异常（缓存键为空）', async () => {
    const h = await harness({});
    await expect(h.service.sendWxaSubscribeMessage(TS, request({ userType: null }))).rejects.toBeInstanceOf(SystemError);
  });
});

describe('小程序凭据：库里启用的客户端优先，否则用默认配置', () => {
  const tokenQuery = (h: Harness): Record<string, string> => Object.fromEntries(h.fake.requests.find((rec) => rec.path === '/cgi-bin/token')?.query ?? []);

  it('库里有启用的客户端：用它的应用编号与密钥，按本租户、用户类型、小程序平台查', async () => {
    const h = await harness({ dbClient: clientRow({ status: 0 }) });
    await h.service.getSubscribeTemplateList(TS, 1);
    expect(tokenQuery(h)).toMatchObject({ appid: 'wxdb', secret: 'secdb' });
    expect(h.clientCalls).toEqual([{ userType: 1, socialType: 34 }]);
    expect(h.redis.data.has('wa:access_token:wxdb')).toBe(true);
  });

  it('库里的客户端已停用：回退默认配置', async () => {
    const h = await harness({ dbClient: clientRow({ status: 1 }) });
    await h.service.getSubscribeTemplateList(TS, 1);
    expect(tokenQuery(h)).toMatchObject({ appid: 'wxdefault', secret: 'secdefault' });
    expect(h.redis.data.has('wa:access_token:wxdefault')).toBe(true);
  });

  it('库里没有客户端：用默认配置；发送时同样', async () => {
    const h = await harness({ dbClient: null });
    await h.service.sendWxaSubscribeMessage(TS, request());
    expect(h.fake.requests.filter((rec) => rec.path === '/cgi-bin/token').map((rec) => rec.query.get('appid'))).toEqual(['wxdefault']);
    expect(h.sends()).toHaveLength(1);
  });

  it('库里没有客户端、也没有默认配置：不发请求，按微信错误处理', async () => {
    const h = await harness({ dbClient: null, wxaOptions: { ...OPTIONS, defaultAppid: '', defaultSecret: '' } });
    const error = await failure(h.service.getSubscribeTemplateList(TS, 1));
    expect(error.code).toBe(1_002_018_202);
    expect(h.fake.requests).toHaveLength(0);
  });
});

describe('控制器', () => {
  it('路由：POST、system:social-client:query', () => {
    const route = registeredRoutes().find((item) => item.path === '/admin-api/system/social-client/send-subscribe-message');
    expect(route).toBeDefined();
    expect(route?.method).toBe('POST');
    expect(route?.access.permissions).toEqual(['system:social-client:query']);
    expect(route?.access.permitAll).toBeUndefined();
  });

  function dto(values: Partial<SocialWxaSubscribeMessageSendReqDTO>): SocialWxaSubscribeMessageSendReqDTO {
    return Object.assign(new SocialWxaSubscribeMessageSendReqDTO(), { userId: null, userType: null, templateTitle: null, page: null, messages: null }, values);
  }

  it('先判定权限（tenantScope）再调用服务，成功返回 200 空响应体', async () => {
    const order: string[] = [];
    const sendWxaSubscribeMessage = vi.fn((..._args: unknown[]) => {
      order.push('service');
      return Promise.resolve();
    });
    const controller = new SocialClientSubscribeController({ sendWxaSubscribeMessage } as unknown as SocialWxaService);
    const ctx = {
      tenantScope: () => {
        order.push('authorize');
        return Promise.resolve(TS);
      },
    } as unknown as WebContext;
    const end = vi.fn();
    const status = vi.fn(() => ({ end }));
    const response = { status } as never;

    await controller.sendSubscribeMessage(
      ctx,
      dto({ userId: 9n, userType: 1, templateTitle: 't', page: 'p', messages: { thing1: 'x', amount2: new JsonNumber('1.50'), flag: true, none: null } }),
      response,
    );

    expect(order).toEqual(['authorize', 'service']);
    expect(sendWxaSubscribeMessage).toHaveBeenCalledWith(TS, {
      userId: 9n,
      userType: 1,
      templateTitle: 't',
      page: 'p',
      messages: new Map<string, string | null>([
        ['thing1', 'x'],
        ['amount2', '1.50'],
        ['flag', 'true'],
        ['none', null],
      ]),
    });
    expect(status).toHaveBeenCalledWith(200);
    expect(end).toHaveBeenCalledWith();
  });

  it('messages 类型不对：400，先于权限判定', async () => {
    const tenantScope = vi.fn();
    const controller = new SocialClientSubscribeController({} as unknown as SocialWxaService);
    const ctx = { tenantScope } as unknown as WebContext;
    const response = { status: vi.fn() } as never;
    for (const messages of ['abc', [], new JsonNumber('1'), { thing1: { a: 1 } }] as const) {
      const error = await failure(controller.sendSubscribeMessage(ctx, dto({ messages: messages as never }), response));
      expect(error.code).toBe(400);
    }
    expect(tenantScope).not.toHaveBeenCalled();
  });
});

describe('辅助函数', () => {
  it('toMessageMap：null、对象，值按 Jackson 转成字符串', () => {
    expect(toMessageMap(null)).toBeNull();
    expect([...(toMessageMap({}) ?? [])]).toEqual([]);
    expect(() => toMessageMap('')).toThrowError('请求参数类型错误:');
    expect(() => toMessageMap({ a: ['x'] })).toThrowError('请求参数类型错误:messages.a');
    expect(() => toMessageMap('x')).toThrowError('请求参数类型错误:messages');
  });

  it('wxaOptionsFromEnv：默认值与覆盖', () => {
    expect(wxaOptionsFromEnv({})).toEqual({ defaultAppid: '', defaultSecret: '', miniprogramState: 'formal' });
    expect(wxaOptionsFromEnv({ YUDAO_WXA_APPID: 'a', YUDAO_WXA_SECRET: 's', YUDAO_WXA_SUBSCRIBE_MINIPROGRAM_STATE: 'trial' })).toEqual({
      defaultAppid: 'a',
      defaultSecret: 's',
      miniprogramState: 'trial',
    });
    expect(wxaOptionsFromEnv({ YUDAO_WXA_SUBSCRIBE_MINIPROGRAM_STATE: '' }).miniprogramState).toBe('formal');
  });

  it('resetValue：按字段名前缀裁剪（WxMaSubscribeMessage#resetValue）', () => {
    const cases: Array<[string, string | null, string]> = [
      ['thing1', null, '-'],
      ['thing1', '   ', '-'],
      ['thing1', '12345678901234567890', '12345678901234567890'],
      ['thing1', '123456789012345678901', '12345678901234567...'],
      ['other1', 'x'.repeat(50), 'x'.repeat(50)],
      ['number1', '￥12,345.60元', '12345.60'],
      ['number1', 'abc', '0'],
      ['number1', '1.2.3', '0'],
      ['number1', '-.5', '-.5'],
      ['number1', '9'.repeat(40), '9'.repeat(32)],
      ['letter1', 'ab12cd', 'abcd'],
      ['letter1', '123', 'A'],
      ['symbol1', 'ab！？，。…', '！？，。…'],
      ['symbol1', 'abc', '-'],
      ['symbol1', '！？，。…；：', '！？，。…'],
      ['character_string1', 'AB中12', 'AB12'],
      ['character_string1', '中文', '0'],
      ['phone_number1', '+86-138+0013', '+86-1380013'],
      ['phone_number1', '86+138', '86138'],
      ['phone_number1', 'abc', '0'],
      ['phone_number1', '1'.repeat(20), '1'.repeat(17)],
      ['car_number1', '京A12345678', '京A123456'],
      ['name1', '张三123', '张三'],
      ['name1', '张三三三三三三三三三三', '张三三三三三三...'],
      ['name1', 'Alexander the Great of Macedon', 'Alexander the Gre...'],
      ['name1', '123', '-'],
      ['phrase1', 'ab审核通过中', '审核通过中'],
      ['phrase1', 'abc', '好'],
      ['phrase1', '一二三四五六七', '一二三四五'],
    ];
    for (const [name, value, expected] of cases) {
      expect(resetValue(name, value), `${name}=${value}`).toBe(expected);
    }
  });

  it('subscribeMessageJson：字段名与可选项', () => {
    const base: SubscribeMessage = { toUser: 'o', templateId: 't', page: null, miniprogramState: null, lang: null, data: null };
    expect(JSON.parse(subscribeMessageJson(base))).toEqual({ touser: 'o', template_id: 't', data: {} });
    const full: SubscribeMessage = { ...base, page: 'p', miniprogramState: 'formal', lang: 'zh_CN', data: [{ name: 'k', value: 'v' }, { name: 'k', value: 'w' }] };
    expect(JSON.parse(subscribeMessageJson(full))).toEqual({
      touser: 'o',
      template_id: 't',
      page: 'p',
      miniprogram_state: 'formal',
      lang: 'zh_CN',
      data: { k: { value: 'w' } },
    });
  });
});
