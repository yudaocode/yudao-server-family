import 'reflect-metadata';

import type { DataSource, EntityManager } from 'typeorm';
import { describe, expect, it } from 'vitest';

import { type ServiceException, SystemError } from '../../../framework/common/exception/service-exception.js';
import { ZoneClock } from '../../../framework/db/zone-clock.js';
import { TenantScope } from '../../../framework/tenant/tenant-scope.js';
import { LongList } from '../../../framework/web/binding/request-params.js';
import { DemoErrorCodes } from '../demo.error-code.js';
import type { Demo01ContactSaveReqVO } from './demo01-contact.dto.js';
import type { Demo01Contact, Demo01ContactRepository } from './demo01-contact.repository.js';
import { Demo01ContactService } from './demo01-contact.service.js';

const clock = new ZoneClock('Asia/Shanghai');
const dataSource = { manager: { marker: 'manager' } as unknown as EntityManager } as unknown as DataSource;
const ts = TenantScope.of(1n);
const time = new Date(1_700_000_000_000);

async function failure(promise: Promise<unknown>): Promise<ServiceException | SystemError> {
  try {
    await promise;
  } catch (error) {
    return error as ServiceException | SystemError;
  }
  throw new Error('应当失败');
}

const contact = (id: bigint): Demo01Contact => ({ id, name: 'n', sex: 1, birthday: time, description: 'd', avatar: null, createTime: time });
const req = (overrides: Partial<Record<keyof Demo01ContactSaveReqVO, unknown>> = {}): Demo01ContactSaveReqVO =>
  ({ id: null, name: '张三', sex: 1, birthday: '2000-01-01 00:00:00', description: '简介', avatar: null, ...overrides }) as Demo01ContactSaveReqVO;
const longs = (...ids: bigint[]): LongList => new LongList(ids, -1);

function build(rows: Demo01Contact[]) {
  const calls = {
    insert: [] as Array<Record<string, unknown>>,
    update: [] as Array<[bigint, Record<string, unknown>]>,
    deleted: [] as Array<[bigint[], Record<string, string | null>]>,
  };
  const repository = {
    selectById: async (_m: EntityManager, _t: TenantScope, _c: ZoneClock, id: bigint) => rows.find((row) => row.id === id) ?? null,
    selectByIds: async (_m: EntityManager, _t: TenantScope, _c: ZoneClock, ids: readonly bigint[]) => rows.filter((row) => ids.includes(row.id)),
    insert: async (_m: EntityManager, _t: TenantScope, values: Record<string, unknown>) => {
      calls.insert.push(values);
      return (values.id as bigint | undefined) ?? 100n;
    },
    updateById: async (_m: EntityManager, _t: TenantScope, id: bigint, values: Record<string, unknown>) => {
      calls.update.push([id, values]);
      return 1;
    },
    deleteByIds: async (_m: EntityManager, _t: TenantScope, ids: readonly bigint[], audit: Record<string, string | null>) => {
      calls.deleted.push([[...ids], audit]);
      return ids.length;
    },
  } as unknown as Demo01ContactRepository;
  return { service: new Demo01ContactService(dataSource, repository, clock), calls };
}

describe('Demo01ContactService', () => {
  it('创建：写入非 null 字段与审计列，null 的头像不写；请求指定 id 时用该 id', async () => {
    const { service, calls } = build([]);
    expect(await service.createDemo01Contact(ts, 9n, req())).toBe(100n);
    expect(calls.insert[0]).toMatchObject({ name: '张三', sex: 1, birthday: '2000-01-01 00:00:00', description: '简介', creator: '9' });
    expect(calls.insert[0]).not.toHaveProperty('avatar');
    expect(await service.createDemo01Contact(ts, 9n, req({ id: 55n }))).toBe(55n);
  });

  it('修改：不存在（含 id 为 null）报 DEMO01_CONTACT_NOT_EXISTS，存在则只更新非 null 字段', async () => {
    const { service, calls } = build([contact(1n)]);
    expect(await failure(service.updateDemo01Contact(ts, 9n, req({ id: 2n })))).toMatchObject({ code: DemoErrorCodes.DEMO01_CONTACT_NOT_EXISTS.code });
    expect(await failure(service.updateDemo01Contact(ts, 9n, req({ id: null })))).toMatchObject({ code: DemoErrorCodes.DEMO01_CONTACT_NOT_EXISTS.code });
    expect(calls.update).toHaveLength(0);
    await service.updateDemo01Contact(ts, 9n, req({ id: 1n, description: null }));
    expect(calls.update[0]![0]).toBe(1n);
    expect(calls.update[0]![1]).toMatchObject({ name: '张三', updater: '9' });
    expect(calls.update[0]![1]).not.toHaveProperty('description');
  });

  it('删除：不存在报错，存在则带审计逻辑删除', async () => {
    const { service, calls } = build([contact(1n)]);
    expect(await failure(service.deleteDemo01Contact(ts, 9n, 2n))).toMatchObject({ code: DemoErrorCodes.DEMO01_CONTACT_NOT_EXISTS.code });
    await service.deleteDemo01Contact(ts, 9n, 1n);
    expect(calls.deleted).toEqual([[[1n], expect.objectContaining({ updater: '9' })]]);
  });

  it('批量删除：全部存在才删；缺失、null 成员、重复编号报不存在；空集合是系统异常', async () => {
    const { service, calls } = build([contact(1n), contact(2n)]);
    await service.deleteDemo01ContactList(ts, 9n, longs(1n, 2n));
    expect(calls.deleted[0]![0]).toEqual([1n, 2n]);
    const notExists = { code: DemoErrorCodes.DEMO01_CONTACT_NOT_EXISTS.code };
    expect(await failure(service.deleteDemo01ContactList(ts, 9n, longs(1n, 3n)))).toMatchObject(notExists);
    expect(await failure(service.deleteDemo01ContactList(ts, 9n, new LongList([1n], 0)))).toMatchObject(notExists);
    expect(await failure(service.deleteDemo01ContactList(ts, 9n, longs(1n, 1n)))).toMatchObject(notExists);
    expect(await failure(service.deleteDemo01ContactList(ts, 9n, new LongList([], -1)))).toBeInstanceOf(SystemError);
    expect(calls.deleted).toHaveLength(1);
  });
});
