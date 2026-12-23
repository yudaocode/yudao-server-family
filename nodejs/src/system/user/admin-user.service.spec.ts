import { describe, expect, it } from 'vitest';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import { DataPermissionScope } from '../../framework/datapermission/data-permission.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import type { OperateLogRequest } from '../../framework/operatelog/operate-log.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { ErrorCodes } from '../enums/error-code.js';
import { AdminUserService } from './admin-user.service.js';
import { UserSaveReqVO } from './user.dto.js';

const ts = TenantScope.of(1n);
const ds = DataPermissionScope.ignore('单测：不过滤数据权限');
const op = { userId: 1n } as OperateLogRequest;

/** 只有查重会访问的库：taken 是已被占用的列值，queried 记下查过的列。 */
function harness(taken: Record<string, string> = {}) {
  const queried: string[] = [];
  const userPosts: [userId: bigint, postIds: readonly bigint[]][] = [];
  const dataSource = {
    transaction: async (work: (manager: unknown) => Promise<unknown>) => {
      const before = userPosts.length;
      try {
        return await work({});
      } catch (e) {
        userPosts.length = before;
        throw e;
      }
    },
  };
  const repository = {
    selectOne: (_m: unknown, _ts: unknown, _ds: unknown, _clock: unknown, column: string, value: unknown) => {
      queried.push(column);
      return Promise.resolve(taken[column] === value ? { id: 5n } : null);
    },
  };
  const posts = {
    validatePostList: () => Promise.resolve(),
    insertUserPosts: (_m: unknown, _ts: unknown, _operator: unknown, userId: bigint, postIds: readonly bigint[]) => {
      userPosts.push([userId, postIds]);
      return Promise.resolve();
    },
  };
  const service = new (AdminUserService as unknown as new (...args: unknown[]) => AdminUserService)(
    dataSource,
    new ZoneClock('Asia/Shanghai'),
    repository,
    {},
    {},
    posts,
  );
  return { service, queried, userPosts };
}

function request(values: Partial<UserSaveReqVO>): UserSaveReqVO {
  return Object.assign(new UserSaveReqVO(), {
    id: null, username: 'user0001', nickname: null, remark: null, deptId: null, postIds: null, email: null, mobile: null,
    sex: null, avatar: null, password: 'pass1234', ...values,
  });
}

describe('AdminUserServiceImpl#updateUser 不带编号', () => {
  it('账号已被占用：用户账号已经存在', async () => {
    const { service } = harness({ username: 'user0001' });
    await expect(service.updateUser(op, ts, ds, request({ nickname: '昵称' }))).rejects.toMatchObject({
      code: ErrorCodes.USER_USERNAME_EXISTS.code,
    });
  });

  it('带昵称或头像：Java 比较修改前的昵称、头像时出错，系统异常，岗位一起回滚', async () => {
    for (const values of [{ nickname: '昵称' }, { nickname: '' }, { avatar: 'a.png' }, { nickname: '昵称', postIds: [1n] }]) {
      const { service, userPosts } = harness();
      await expect(service.updateUser(op, ts, ds, request(values))).rejects.toBeInstanceOf(SystemError);
      expect(userPosts).toEqual([]);
    }
  });

  it('昵称、头像都是 null 且没有岗位：没有效果，返回成功', async () => {
    const { service, userPosts } = harness();
    await expect(service.updateUser(op, ts, ds, request({ postIds: [] }))).resolves.toBeUndefined();
    expect(userPosts).toEqual([]);
  });

  it('只带岗位：Java 插入的 user_id 为列默认值 0，每次都插入，返回成功', async () => {
    const { service, userPosts } = harness();
    for (let i = 0; i < 2; i++) {
      await expect(service.updateUser(op, ts, ds, request({ postIds: [2n, 1n] }))).resolves.toBeUndefined();
    }
    expect(userPosts).toEqual([
      [0n, [1n, 2n]],
      [0n, [1n, 2n]],
    ]);
  });
});

describe('AdminUserServiceImpl 的唯一性校验', () => {
  it('手机、邮箱按 StrUtil.isBlank 跳过，包括全角空格与 U+2800', async () => {
    const { service, queried } = harness();
    await service.updateUser(op, ts, ds, request({ mobile: '\u3000', email: '\u2800' }));
    expect(queried).toEqual(['username']);
  });
});
