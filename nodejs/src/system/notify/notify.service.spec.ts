import 'reflect-metadata';

import type { DataSource, EntityManager } from 'typeorm';
import { describe, expect, it } from 'vitest';

import { ZoneClock } from '../../framework/db/zone-clock.js';
import { type ServiceException, SystemError } from '../../framework/common/exception/service-exception.js';
import { parseJavaJson } from '../../framework/common/util/json/json-value.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { NotifyMessageRepository } from './notify-message.repository.js';
import { NotifyMessageService } from './notify-message.service.js';
import { NotifySendService } from './notify-send.service.js';
import type { NotifyTemplate, NotifyTemplateRepository } from './notify-template.repository.js';
import { NotifyTemplateService } from './notify-template.service.js';
import type { NotifyTemplateSaveReqVO } from './notify.dto.js';

const clock = new ZoneClock('Asia/Shanghai');
const manager = { marker: 'manager' } as unknown as EntityManager;
const dataSource = { manager } as unknown as DataSource;
const createTime = new Date(1_700_000_000_000);

function template(overrides: Partial<NotifyTemplate> = {}): NotifyTemplate {
  return {
    id: 7n,
    name: '模板',
    code: 'c',
    type: 1,
    nickname: '昵称',
    content: '你好 {name}，金额 {amount}',
    params: '["name","amount"]',
    status: 0,
    remark: null,
    createTime,
    ...overrides,
  };
}

async function failure(promise: Promise<unknown>): Promise<ServiceException | SystemError> {
  try {
    await promise;
  } catch (error) {
    return error as ServiceException | SystemError;
  }
  throw new Error('应当失败');
}

describe('NotifyTemplateService', () => {
  function build(rows: NotifyTemplate[]) {
    const calls = { insert: [] as Array<Record<string, unknown>>, update: [] as Array<[bigint, Record<string, unknown>]>, deleted: [] as Array<[bigint[], Record<string, string | null>]> };
    const repository = {
      selectById: async (_m: EntityManager, _c: ZoneClock, id: bigint) => rows.find((row) => row.id === id) ?? null,
      selectByCode: async (_m: EntityManager, _c: ZoneClock, code: string, limit: number) => rows.filter((row) => row.code === code).slice(0, limit),
      insert: async (_m: EntityManager, values: Record<string, unknown>) => {
        calls.insert.push(values);
        // 同 MySQL 上的 insertRow：请求指定了 id 时返回该值，否则为自增值
        return (values.id as bigint | undefined) ?? 100n;
      },
      updateById: async (_m: EntityManager, id: bigint, values: Record<string, unknown>) => {
        calls.update.push([id, values]);
        return 1;
      },
      deleteByIds: async (_m: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>) => {
        calls.deleted.push([[...ids], audit]);
        return ids.length;
      },
    } as unknown as NotifyTemplateRepository;
    return { service: new NotifyTemplateService(dataSource, repository, clock), calls };
  }

  const req = (overrides: Partial<Record<keyof NotifyTemplateSaveReqVO, unknown>>): NotifyTemplateSaveReqVO =>
    ({ id: null, name: '名', code: 'new', type: 1, nickname: '昵', content: '你好 {name} {name}', status: 0, remark: null, ...overrides }) as NotifyTemplateSaveReqVO;

  it('创建：参数名从内容解析写成 JSON 数组，审计列总写（匿名为 NULL），请求里的 id 照写，remark 为 null 不写', async () => {
    const { service, calls } = build([]);
    expect(await service.createNotifyTemplate(5n, req({}))).toBe(100n);
    const values = calls.insert[0] ?? {};
    expect(values).toMatchObject({ name: '名', code: 'new', type: 1, nickname: '昵', content: '你好 {name} {name}', params: '["name","name"]', status: 0, creator: '5', updater: '5' });
    expect('remark' in values).toBe(false);
    expect('id' in values).toBe(false);
    expect(String(values.create_time)).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}$/);

    expect(await service.createNotifyTemplate(null, req({ id: 55n, remark: 'r' }))).toBe(55n);
    const withId = calls.insert[1] ?? {};
    // MyBatis-Plus insert 的填充字段不加非空判断：匿名时 creator、updater 写 NULL（不落到列默认值）
    expect(withId).toMatchObject({ id: 55n, remark: 'r', creator: null, updater: null });
  });

  it('创建：编码重复', async () => {
    const { service } = build([template({ code: 'dup' })]);
    const error = await failure(service.createNotifyTemplate(1n, req({ code: 'dup' })));
    expect(error).toMatchObject({ code: 1_002_026_001, message: '已经存在编码为【dup】的站内信模板' });
  });

  it('修改：id 为 null 或不存在报模板不存在；编码被其它模板占用报重复；自己的编码可保留', async () => {
    const { service, calls } = build([template({ id: 1n, code: 'a' }), template({ id: 2n, code: 'b' })]);
    expect(await failure(service.updateNotifyTemplate(1n, req({ id: null })))).toMatchObject({ code: 1_002_026_000 });
    expect(await failure(service.updateNotifyTemplate(1n, req({ id: 9n })))).toMatchObject({ code: 1_002_026_000 });
    expect(await failure(service.updateNotifyTemplate(1n, req({ id: 1n, code: 'b' })))).toMatchObject({ code: 1_002_026_001 });
    await service.updateNotifyTemplate(1n, req({ id: 1n, code: 'a', content: '无参数' }));
    expect(calls.update).toHaveLength(1);
    const [id, values] = calls.update[0] ?? [0n, {}];
    expect(id).toBe(1n);
    expect(values).toMatchObject({ code: 'a', params: '[]', updater: '1' });
    expect('remark' in values).toBe(false);
    expect('id' in values).toBe(false);
  });

  it('删除：单删先校验存在并填充审计列，批删不校验', async () => {
    const { service, calls } = build([template({ id: 1n })]);
    expect(await failure(service.deleteNotifyTemplate(1n, 9n))).toMatchObject({ code: 1_002_026_000 });
    await service.deleteNotifyTemplate(3n, 1n);
    await service.deleteNotifyTemplateList(null, [8n, 9n]);
    expect(calls.deleted[0]?.[0]).toEqual([1n]);
    expect(calls.deleted[0]?.[1]).toMatchObject({ updater: '3' });
    expect(calls.deleted[1]?.[0]).toEqual([8n, 9n]);
    expect(calls.deleted[1]?.[1]).toEqual({ update_time: expect.any(String), updater: null });
  });

  it('按编码取模板（selectOne）：多于一行按系统异常', async () => {
    const { service } = build([template({ id: 1n, code: 'x' }), template({ id: 2n, code: 'x' })]);
    await expect(service.getNotifyTemplateByCode('x')).rejects.toBeInstanceOf(SystemError);
    expect(await service.getNotifyTemplateByCode('none')).toBeNull();
  });
});

describe('NotifySendService', () => {
  function build(found: NotifyTemplate | null) {
    const inserted: Array<{ ts: TenantScope; values: Record<string, unknown> }> = [];
    const templates = { getNotifyTemplateByCode: async () => found } as unknown as NotifyTemplateService;
    const messages = {
      insert: async (_m: EntityManager, ts: TenantScope, values: Record<string, unknown>) => {
        inserted.push({ ts, values });
        return 200n;
      },
    } as unknown as NotifyMessageRepository;
    return { service: new NotifySendService(dataSource, templates, messages, clock), inserted };
  }

  const ts = TenantScope.of(1n);
  const params = (json: string) => parseJavaJson(json);

  it('模板不存在', async () => {
    const { service } = build(null);
    const error = await failure(service.sendSingleNotify(ts, 1n, 2n, 2, 'c', params('{}')));
    expect(error).toMatchObject({ code: 1_002_026_000, message: '站内信模版不存在' });
  });

  it('模板关闭时不发送，返回 null（不校验参数）', async () => {
    const { service, inserted } = build(template({ status: 1 }));
    expect(await service.sendSingleNotify(ts, 1n, 2n, 2, 'c', parseJavaJson('null'))).toBeNull();
    expect(inserted).toHaveLength(0);
  });

  it('参数逐个校验不为 null，缺失报第一个缺失的参数名', async () => {
    const { service } = build(template());
    for (const json of ['{"amount":1}', '{"name":null,"amount":1}']) {
      const error = await failure(service.sendSingleNotify(ts, 1n, 2n, 2, 'c', params(json)));
      expect(error).toMatchObject({ code: 1_002_028_000, message: '模板参数(name)缺失' });
    }
    const error = await failure(service.sendSingleNotify(ts, 1n, 2n, 2, 'c', params('{"name":"a"}')));
    expect(error).toMatchObject({ message: '模板参数(amount)缺失' });
  });

  it('模板的参数名里有 null（历史数据）报「模板参数(null)缺失」', async () => {
    const { service } = build(template({ params: '[null]' }));
    const error = await failure(service.sendSingleNotify(ts, 1n, 2n, 2, 'c', params('{"a":1}')));
    expect(error).toMatchObject({ code: 1_002_028_000, message: '模板参数(null)缺失' });
  });

  it('templateParams 为 null：模板有参数时系统异常，没有参数时写库前系统异常', async () => {
    const withParams = build(template());
    expect(await failure(withParams.service.sendSingleNotify(ts, 1n, 2n, 2, 'c', parseJavaJson('null')))).toBeInstanceOf(SystemError);
    const withoutParams = build(template({ params: '[]', content: '无参数' }));
    expect(await failure(withoutParams.service.sendSingleNotify(ts, 1n, 2n, 2, 'c', parseJavaJson('null')))).toBeInstanceOf(SystemError);
    expect(withoutParams.inserted).toHaveLength(0);
  });

  it('模板的 params 列为 NULL 或不是字符串数组时系统异常', async () => {
    for (const column of [null, '{"a":1}', '[{}]']) {
      const { service } = build(template({ params: column }));
      expect(await failure(service.sendSingleNotify(ts, 1n, 2n, 2, 'c', params('{"name":"a","amount":1}')))).toBeInstanceOf(SystemError);
    }
  });

  it('发送：内容按 StrUtil.format，参数按 Jackson 写库，未读，带租户与审计列', async () => {
    const { service, inserted } = build(template());
    const id = await service.sendSingleNotify(ts, 9n, 5n, 2, 'c', params('{"amount":9.5,"name":"张三","extra":{"k":[1,null]}}'));
    expect(id).toBe(200n);
    const { ts: usedScope, values } = inserted[0] ?? { ts: null, values: {} };
    expect(usedScope).toBe(ts);
    expect(values).toMatchObject({
      user_id: 5n,
      user_type: 2,
      template_id: 7n,
      template_code: 'c',
      template_type: 1,
      template_nickname: '昵称',
      template_content: '你好 张三，金额 9.5',
      template_params: '{"amount":9.5,"name":"张三","extra":{"k":[1,null]}}',
      read_status: 0,
      creator: '9',
      updater: '9',
    });
  });

  it('用户类型：只有会员（1）按会员，其它按管理员', () => {
    expect([1, 2, 0, 3, -1].map((type) => NotifySendService.sendUserType(type))).toEqual([1, 2, 2, 2, 2]);
  });
});

describe('NotifyMessageService', () => {
  function build() {
    const calls = { list: [] as number[], update: [] as Array<{ ids: readonly bigint[] | null; values: Record<string, unknown> }> };
    const repository = {
      selectUnreadList: async (_m: EntityManager, _ts: TenantScope, _c: ZoneClock, _u: bigint, _t: number, size: number) => {
        calls.list.push(size);
        return [];
      },
      updateRead: async (_m: EntityManager, _ts: TenantScope, ids: readonly bigint[] | null, _u: bigint, _t: number, values: Record<string, unknown>) => {
        calls.update.push({ ids, values });
        return 1;
      },
    } as unknown as NotifyMessageRepository;
    return { service: new NotifyMessageService(dataSource, repository, clock), calls };
  }

  const ts = TenantScope.of(1n);

  it('未读列表：size 为负数系统异常，为 0 不查库', async () => {
    const { service, calls } = build();
    expect(await failure(service.getUnreadNotifyMessageList(ts, 1n, 2, -1))).toBeInstanceOf(SystemError);
    expect(await service.getUnreadNotifyMessageList(ts, 1n, 2, 0)).toEqual([]);
    expect(calls.list).toEqual([]);
    await service.getUnreadNotifyMessageList(ts, 1n, 2, 10);
    expect(calls.list).toEqual([10]);
  });

  // update(entity, wrapper) 带实体，MyBatis-Plus 照填 update_time、updater（匿名为 NULL）
  it('标记已读：写 read_status、read_time、update_time、updater', async () => {
    const { service, calls } = build();
    await service.updateNotifyMessageRead(ts, 4n, [1n, 2n], 4n, 2);
    await service.updateAllNotifyMessageRead(ts, null, 4n, 2);
    expect(calls.update[0]?.ids).toEqual([1n, 2n]);
    expect(calls.update[0]?.values).toMatchObject({ read_status: 1, updater: '4' });
    expect(calls.update[0]?.values.read_time).toBe(calls.update[0]?.values.update_time);
    expect(calls.update[1]?.ids).toBeNull();
    expect(Object.keys(calls.update[1]?.values ?? {}).sort()).toEqual(['read_status', 'read_time', 'update_time', 'updater']);
    expect(calls.update[1]?.values.updater).toBeNull();
  });
});
