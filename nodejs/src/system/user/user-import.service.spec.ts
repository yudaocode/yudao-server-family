import { describe, expect, it } from 'vitest';

import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ServiceException, SystemError } from '../../framework/common/exception/service-exception.js';
import type { JavaValue } from '../../framework/common/util/json/json-value.js';
import { DataPermissionScope } from '../../framework/datapermission/data-permission.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { ROLE_CODE_SUPER_ADMIN } from '../enums/index.js';
import { UserImportService, userSaveViolations, UserImportErrorCodes } from './user-import.service.js';
import { UserSaveReqVO } from './user.dto.js';
import type { UserImportExcelVO } from './user.excel.js';

interface FakeUser {
  id: bigint;
  username: string;
  mobile: string | null;
  email: string | null;
  outOfScope?: boolean;
}

interface Harness {
  service: UserImportService;
  users: FakeUser[];
  inserted: Array<Record<string, unknown>>;
  updated: Array<{ id: bigint; values: Record<string, unknown> }>;
  events: string[];
  revoked: bigint[][];
  uncached: string[][];
  configReads: string[];
  adminIds: Set<bigint>;
  badDepts: Set<bigint>;
}

function harness(options: { initPassword?: string | null; users?: FakeUser[] } = {}): Harness {
  const h: Harness = {
    service: undefined as unknown as UserImportService,
    users: options.users ?? [],
    inserted: [],
    updated: [],
    events: [],
    revoked: [],
    uncached: [],
    configReads: [],
    adminIds: new Set(),
    badDepts: new Set(),
  };
  const dataSource = {
    transaction: async (_level: string, work: (manager: unknown) => Promise<unknown>) => {
      h.events.push('begin');
      const result = await work({});
      h.events.push('commit');
      return result;
    },
  };
  const repository = {
    selectFirst: (_m: unknown, _ts: unknown, ds: DataPermissionScope, _clock: unknown, column: keyof FakeUser, value: unknown) => {
      h.events.push(`select:${column}:${String(value)}`);
      const found = h.users.find((u) => u[column] === value && (ds.ignored || u.outOfScope !== true));
      return Promise.resolve(found === undefined ? null : { id: found.id, username: found.username });
    },
    lockById: () => Promise.resolve(true),
    updateById: (_m: unknown, _ts: unknown, _ds: unknown, id: bigint, values: Record<string, unknown>) => {
      h.updated.push({ id, values });
      return Promise.resolve(1);
    },
    insert: (_m: unknown, _ts: unknown, values: Record<string, unknown>) => {
      h.inserted.push(values);
      h.users.push({
        id: BigInt(1000 + h.inserted.length),
        username: values.username as string,
        mobile: (values.mobile as string | undefined) ?? null,
        email: (values.email as string | undefined) ?? null,
      });
      return Promise.resolve(BigInt(1000 + h.inserted.length));
    },
  };
  const depts = {
    validateDeptList: (_ts: unknown, _ds: unknown, ids: bigint[]) => {
      h.events.push(`dept:${ids.join(',')}`);
      return ids.some((id) => h.badDepts.has(id))
        ? Promise.reject(new ServiceException(1_002_004_006, '部门(x)不处于开启状态，不允许选择'))
        : Promise.resolve();
    },
  };
  const permissions = {
    getUserRoleIds: (_ts: unknown, id: bigint) => Promise.resolve(h.adminIds.has(id) ? [1n] : []),
  };
  const roles = {
    getRolesByIds: () => Promise.resolve([{ code: ROLE_CODE_SUPER_ADMIN }]),
  };
  const tokens = {
    removeAdminUserTokens: (_m: unknown, _ts: unknown, ids: bigint[]) => {
      h.events.push('revoke');
      h.revoked.push(ids);
      return Promise.resolve(ids.map(String));
    },
    uncacheAfterCommit: (keys: string[]) => {
      h.events.push('uncache');
      h.uncached.push(keys);
      return Promise.resolve();
    },
  };
  const configs = {
    getConfigValueByKey: (key: string) => {
      h.configReads.push(key);
      return Promise.resolve(options.initPassword === undefined ? 'init1234' : options.initPassword);
    },
  };
  h.service = new (UserImportService as unknown as new (...args: unknown[]) => UserImportService)(
    dataSource,
    new ZoneClock('Asia/Shanghai'),
    repository,
    depts,
    permissions,
    roles,
    tokens,
    configs,
  );
  return h;
}

const ts = TenantScope.of(1n);
const ds = DataPermissionScope.ignore('单测：不过滤数据权限');
const scoped = DataPermissionScope.of(9n, { all: false, self: true, deptIds: [] });

function row(overrides: Partial<UserImportExcelVO> = {}): UserImportExcelVO {
  return { username: 'user0001', nickname: '昵称', deptId: null, email: null, mobile: null, sex: null, status: null, ...overrides };
}

/** 按 JSON 文本里的出现顺序取键值对（Object.entries 会把数字样的键提前）。 */
function failures(value: JavaValue): Array<[string, string]> {
  const json = value.toJson();
  return [...json.matchAll(/"((?:[^"\\]|\\.)*)":"((?:[^"\\]|\\.)*)"/g)].map((m): [string, string] => [m[1]!, m[2]!]);
}

describe('userSaveViolations', () => {
  it('字段违规按 字段: 文案 以 , 连接', () => {
    const req = new UserSaveReqVO();
    Object.assign(req, { id: null, username: 'ab', nickname: null, mobile: '123', email: 'bad', password: 'init1234' });
    const text = userSaveViolations(req);
    expect(text).toContain('username: 用户账号长度为 4-30 个字符');
    expect(text).toContain('mobile: 手机号格式不正确');
    expect(text).toContain('email: 邮箱格式不正确');
    expect(text.split(', ').length).toBeGreaterThanOrEqual(3);
  });
});

describe('UserImportService#importUserList', () => {
  it('导入数据为空：先于配置读取报错', async () => {
    const h = harness();
    await expect(h.service.importUserList(1n, ts, ds, [], false)).rejects.toMatchObject({
      code: UserImportErrorCodes.USER_IMPORT_LIST_IS_EMPTY.code,
    });
    expect(h.configReads).toEqual([]);
  });

  it('初始密码未配置：不开事务', async () => {
    for (const initPassword of [null, '']) {
      const h = harness({ initPassword });
      await expect(h.service.importUserList(1n, ts, ds, [row()], false)).rejects.toMatchObject({
        code: UserImportErrorCodes.USER_IMPORT_INIT_PASSWORD.code,
      });
      expect(h.events).toEqual([]);
    }
  });

  it('新用户插入：密码哈希、空 post_ids，仅写非空字段', async () => {
    const h = harness();
    const resp = await h.service.importUserList(1n, ts, ds, [row({ deptId: 100n, sex: 1, status: 0 })], false);
    expect(resp.createUsernames).toEqual(['user0001']);
    expect(resp.updateUsernames).toEqual([]);
    expect(failures(resp.failureUsernames)).toEqual([]);
    const values = h.inserted[0]!;
    expect(values.post_ids).toBe('[]');
    expect(values.password).not.toBe('init1234');
    expect(String(values.password)).toMatch(/^\$2[aby]\$/);
    expect(values).not.toHaveProperty('email');
    expect(values.dept_id).toBe(100n);
    expect(values.creator).toBe('1');
  });

  it('字段校验先于唯一性与部门校验，空白用户名用「第 N 行」', async () => {
    const h = harness();
    const resp = await h.service.importUserList(1n, ts, ds, [row(), row({ username: null })], false);
    expect(resp.createUsernames).toEqual(['user0001']);
    expect(failures(resp.failureUsernames)).toEqual([['第 2 行', 'username: 用户账号不能为空']]);
  });

  it('手机 → 邮箱 → 部门的校验顺序，失败原因取 ServiceException 文案', async () => {
    const h = harness({ users: [{ id: 5n, username: 'other001', mobile: '13800000000', email: 'a@b.com' }] });
    h.badDepts.add(7n);
    const resp = await h.service.importUserList(
      1n,
      ts,
      ds,
      [
        row({ username: 'aaaa0001', mobile: '13800000000', email: 'a@b.com', deptId: 7n }),
        row({ username: 'aaaa0002', email: 'a@b.com', deptId: 7n }),
        row({ username: 'aaaa0003', deptId: 7n }),
      ],
      false,
    );
    expect(failures(resp.failureUsernames)).toEqual([
      ['aaaa0001', '手机号已经存在'],
      ['aaaa0002', '邮箱已经存在'],
      ['aaaa0003', '部门(x)不处于开启状态，不允许选择'],
    ]);
    const first = h.events.filter((e) => e.startsWith('select:') || e.startsWith('dept:'));
    expect(first.slice(0, 1)).toEqual(['select:mobile:13800000000']);
    expect(h.inserted).toEqual([]);
  });

  it('已存在且不支持更新：用户账号已经存在，范围外的同名账号也一样', async () => {
    const h = harness({
      users: [
        { id: 5n, username: 'exist001', mobile: null, email: null },
        { id: 6n, username: 'hidden01', mobile: null, email: null, outOfScope: true },
      ],
    });
    const resp = await h.service.importUserList(1n, ts, scoped, [row({ username: 'exist001' }), row({ username: 'hidden01' })], true);
    expect(resp.updateUsernames).toEqual(['exist001']);
    expect(failures(resp.failureUsernames)).toEqual([['hidden01', '用户账号已经存在']]);
    const h2 = harness({ users: [{ id: 5n, username: 'exist001', mobile: null, email: null }] });
    const resp2 = await h2.service.importUserList(1n, ts, ds, [row({ username: 'exist001' })], false);
    expect(failures(resp2.failureUsernames)).toEqual([['exist001', '用户账号已经存在']]);
    expect(h2.updated).toEqual([]);
  });

  it('更新只写非 null 字段，禁用的用户在事务内吊销令牌、提交后清缓存', async () => {
    const h = harness({ users: [{ id: 5n, username: 'exist001', mobile: null, email: null }] });
    const resp = await h.service.importUserList(
      1n,
      ts,
      ds,
      [row({ username: 'exist001', nickname: '新昵称', status: CommonStatus.DISABLE })],
      true,
    );
    expect(resp.updateUsernames).toEqual(['exist001']);
    const values = h.updated[0]!.values;
    expect(values.nickname).toBe('新昵称');
    expect(values.status).toBe(CommonStatus.DISABLE);
    expect(values).not.toHaveProperty('email');
    expect(values).not.toHaveProperty('dept_id');
    expect(h.revoked).toEqual([[5n]]);
    const tail = h.events.slice(-3);
    expect(tail).toEqual(['revoke', 'commit', 'uncache']);
    expect(h.uncached).toEqual([['5']]);
  });

  it('禁用管理员失败：记录原因且不更新', async () => {
    const h = harness({ users: [{ id: 5n, username: 'admin001', mobile: null, email: null }] });
    h.adminIds.add(5n);
    const resp = await h.service.importUserList(1n, ts, ds, [row({ username: 'admin001', status: CommonStatus.DISABLE })], true);
    expect(failures(resp.failureUsernames)).toEqual([['admin001', '超级管理员或租户管理员账号不能禁用']]);
    expect(h.updated).toEqual([]);
    expect(h.revoked).toEqual([]);
    expect(h.events.slice(-2)).toEqual(['commit', 'uncache']);
    expect(h.uncached).toEqual([[]]);
  });

  it('同名再次失败覆盖原因、位置不变；数字用户名不被重排', async () => {
    const h = harness({ users: [{ id: 5n, username: '12345678', mobile: null, email: null }] });
    const resp = await h.service.importUserList(
      1n,
      ts,
      ds,
      [
        row({ username: 'zzzz0001', email: 'bad' }),
        row({ username: '12345678', email: 'bad' }),
        row({ username: 'zzzz0001', mobile: '1' }),
      ],
      false,
    );
    const list = failures(resp.failureUsernames);
    expect(list.map(([key]) => key)).toEqual(['zzzz0001', '12345678']);
    expect(list[0]![1]).toBe('mobile: 手机号格式不正确');
    expect(list[1]![1]).toBe('email: 邮箱格式不正确');
  });

  it('新用户昵称为空：系统异常，整体回滚（不提交）', async () => {
    const h = harness();
    await expect(h.service.importUserList(1n, ts, ds, [row({ nickname: null })], false)).rejects.toBeInstanceOf(SystemError);
    expect(h.events).not.toContain('commit');
    expect(h.events).not.toContain('uncache');
  });
});
