import 'reflect-metadata';

import type { DataSource, EntityManager } from 'typeorm';
import { describe, expect, it } from 'vitest';

import { type ServiceException, SystemError } from '../../../framework/common/exception/service-exception.js';
import { ZoneClock } from '../../../framework/db/zone-clock.js';
import { TenantScope } from '../../../framework/tenant/tenant-scope.js';
import { DemoErrorCodes } from '../demo.error-code.js';
import type { Demo02CategorySaveReqVO } from './demo02-category.dto.js';
import type { Demo02Category, Demo02CategoryRepository } from './demo02-category.repository.js';
import { Demo02CategoryService } from './demo02-category.service.js';

const clock = new ZoneClock('Asia/Shanghai');
const manager = { marker: 'manager' } as unknown as EntityManager;
const dataSource = { manager } as unknown as DataSource;
const ts = TenantScope.of(1n);
const createTime = new Date(1_700_000_000_000);

function category(id: bigint, parentId: bigint, name = `n${id}`): Demo02Category {
  return { id, name, parentId, createTime };
}

async function failure(promise: Promise<unknown>): Promise<ServiceException | SystemError> {
  try {
    await promise;
  } catch (error) {
    return error as ServiceException | SystemError;
  }
  throw new Error('应当失败');
}

function req(overrides: Partial<Record<keyof Demo02CategorySaveReqVO, unknown>>): Demo02CategorySaveReqVO {
  return { id: null, name: '新分类', parentId: 0n, ...overrides } as Demo02CategorySaveReqVO;
}

function build(rows: Demo02Category[]) {
  const calls = {
    insert: [] as Array<Record<string, unknown>>,
    update: [] as Array<[bigint, Record<string, unknown>]>,
    deleted: [] as Array<[bigint[], Record<string, string | null>]>,
  };
  const repository = {
    selectById: async (_m: EntityManager, _t: TenantScope, _c: ZoneClock, id: bigint) => rows.find((row) => row.id === id) ?? null,
    selectList: async () => rows,
    selectByParentIdAndName: async (_m: EntityManager, _t: TenantScope, _c: ZoneClock, parentId: bigint, name: string) => {
      const found = rows.filter((row) => row.parentId === parentId && row.name === name);
      if (found.length > 1) {
        throw new SystemError('多行');
      }
      return found[0] ?? null;
    },
    selectCountByParentId: async (_m: EntityManager, _t: TenantScope, parentId: bigint) => BigInt(rows.filter((row) => row.parentId === parentId).length),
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
  } as unknown as Demo02CategoryRepository;
  return { service: new Demo02CategoryService(dataSource, repository, clock), calls };
}

// 树：1 -> 2 -> 3；4 为另一棵树的根下节点
const tree = (): Demo02Category[] => [category(1n, 0n), category(2n, 1n), category(3n, 2n), category(4n, 0n)];

describe('Demo02CategoryService', () => {
  it('创建：父级为根时直接插入，写入 name/parent_id 与审计列', async () => {
    const { service, calls } = build(tree());
    const id = await service.createDemo02Category(ts, 9n, req({ name: '根下新分类', parentId: 0n }));
    expect(id).toBe(100n);
    expect(calls.insert).toHaveLength(1);
    expect(calls.insert[0]).toMatchObject({ name: '根下新分类', parent_id: 0n, creator: '9', updater: '9' });
  });

  it('创建：父级不存在报 DEMO02_CATEGORY_PARENT_NOT_EXITS', async () => {
    const { service, calls } = build(tree());
    const error = await failure(service.createDemo02Category(ts, 9n, req({ parentId: 99n })));
    expect(error).toMatchObject({ code: DemoErrorCodes.DEMO02_CATEGORY_PARENT_NOT_EXITS.code });
    expect(calls.insert).toHaveLength(0);
  });

  it('创建：同一父级下名字重复报 DEMO02_CATEGORY_NAME_DUPLICATE', async () => {
    const { service, calls } = build(tree());
    const error = await failure(service.createDemo02Category(ts, 9n, req({ name: 'n2', parentId: 1n })));
    expect(error).toMatchObject({ code: DemoErrorCodes.DEMO02_CATEGORY_NAME_DUPLICATE.code });
    expect(calls.insert).toHaveLength(0);
  });

  it('创建：不同父级下同名允许', async () => {
    const { service } = build(tree());
    await expect(service.createDemo02Category(ts, 9n, req({ name: 'n2', parentId: 0n }))).resolves.toBe(100n);
  });

  it('修改：分类不存在报 DEMO02_CATEGORY_NOT_EXISTS；id 为 null 同样不存在', async () => {
    const { service, calls } = build(tree());
    expect(await failure(service.updateDemo02Category(ts, 9n, req({ id: 99n })))).toMatchObject({ code: DemoErrorCodes.DEMO02_CATEGORY_NOT_EXISTS.code });
    expect(await failure(service.updateDemo02Category(ts, 9n, req({ id: null })))).toMatchObject({ code: DemoErrorCodes.DEMO02_CATEGORY_NOT_EXISTS.code });
    expect(calls.update).toHaveLength(0);
  });

  it('修改：不能设置自己为父级', async () => {
    const { service } = build(tree());
    const error = await failure(service.updateDemo02Category(ts, 9n, req({ id: 2n, name: 'x', parentId: 2n })));
    expect(error).toMatchObject({ code: DemoErrorCodes.DEMO02_CATEGORY_PARENT_ERROR.code });
  });

  it('修改：父级不存在', async () => {
    const { service } = build(tree());
    const error = await failure(service.updateDemo02Category(ts, 9n, req({ id: 2n, name: 'x', parentId: 99n })));
    expect(error).toMatchObject({ code: DemoErrorCodes.DEMO02_CATEGORY_PARENT_NOT_EXITS.code });
  });

  it('修改：不能把子分类（直接子）设为父级', async () => {
    const { service } = build(tree());
    const error = await failure(service.updateDemo02Category(ts, 9n, req({ id: 1n, name: 'x', parentId: 2n })));
    expect(error).toMatchObject({ code: DemoErrorCodes.DEMO02_CATEGORY_PARENT_IS_CHILD.code });
  });

  it('修改：不能把孙子分类设为父级', async () => {
    const { service } = build(tree());
    const error = await failure(service.updateDemo02Category(ts, 9n, req({ id: 1n, name: 'x', parentId: 3n })));
    expect(error).toMatchObject({ code: DemoErrorCodes.DEMO02_CATEGORY_PARENT_IS_CHILD.code });
  });

  it('修改：名字与同父级其它分类重复报错，保持自己的名字不报错', async () => {
    const { service, calls } = build(tree());
    const duplicate = await failure(service.updateDemo02Category(ts, 9n, req({ id: 4n, name: 'n1', parentId: 0n })));
    expect(duplicate).toMatchObject({ code: DemoErrorCodes.DEMO02_CATEGORY_NAME_DUPLICATE.code });
    await service.updateDemo02Category(ts, 9n, req({ id: 4n, name: 'n4', parentId: 0n }));
    expect(calls.update).toHaveLength(1);
  });

  it('修改：合法移动到另一分支，只写非 null 字段并带 updater', async () => {
    const { service, calls } = build(tree());
    await service.updateDemo02Category(ts, 9n, req({ id: 3n, name: '改名', parentId: 4n }));
    expect(calls.update[0]![0]).toBe(3n);
    expect(calls.update[0]![1]).toMatchObject({ name: '改名', parent_id: 4n, updater: '9' });
  });

  it('删除：不存在报 NOT_EXISTS；存在子分类报 EXITS_CHILDREN；叶子可删并带审计', async () => {
    const { service, calls } = build(tree());
    expect(await failure(service.deleteDemo02Category(ts, 9n, 99n))).toMatchObject({ code: DemoErrorCodes.DEMO02_CATEGORY_NOT_EXISTS.code });
    expect(await failure(service.deleteDemo02Category(ts, 9n, 1n))).toMatchObject({ code: DemoErrorCodes.DEMO02_CATEGORY_EXITS_CHILDREN.code });
    expect(calls.deleted).toHaveLength(0);
    await service.deleteDemo02Category(ts, 9n, 3n);
    expect(calls.deleted).toHaveLength(1);
    expect(calls.deleted[0]![0]).toEqual([3n]);
    expect(calls.deleted[0]![1]).toMatchObject({ updater: '9' });
  });

  it('同父级同名存在多行时按系统异常抛出（对应 Java TooManyResultsException）', async () => {
    const { service } = build([category(1n, 0n, 'dup'), category(2n, 0n, 'dup')]);
    const error = await failure(service.createDemo02Category(ts, 9n, req({ name: 'dup', parentId: 0n })));
    expect(error).toBeInstanceOf(SystemError);
  });
});
