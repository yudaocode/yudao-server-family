/**
 * 列映射：bigint、bit(1)（PostgreSQL 为 bool）、datetime（PostgreSQL 为 timestamp）经 TypeORM 查询构造与 mysql2、pg 的实际取值。
 */
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import { TenantScope } from '../../src/framework/tenant/tenant-scope.js';
import type { RedisClient } from '../../src/framework/redis/redis.js';
import { PermissionRepository } from '../../src/system/permission/permission.repository.js';
import { TenantRepository } from '../../src/system/tenant/tenant.repository.js';
import { UserRepository } from '../../src/system/user/user.repository.js';
import type { DataSource } from 'typeorm';
import { clock, connect, createTenant, createUser, disconnect, exec, isPostgres, suffix } from './support.js';

let resources: { dataSource: DataSource; redis: RedisClient };

beforeAll(async () => {
  resources = await connect();
});

afterAll(async () => {
  await disconnect(resources);
});

describe(`${isPostgres() ? 'PostgreSQL' : 'MySQL'} 列映射`, () => {
  it('超过 2^53 的 bigint 主键按 bigint 读出，不丢精度', async () => {
    const { dataSource } = resources;
    const big = 9007199254740993n + BigInt(Math.floor(Math.random() * 1000));
    await exec(
      dataSource,
      'INSERT INTO system_tenant (id, name, contact_name, status, websites, package_id, expire_time, account_count) ' +
        "VALUES (?, ?, 'it', 0, '', 0, '2099-01-01 00:00:00', 1)",
      [big.toString(), `it-big-${suffix()}`],
    );
    const tenant = await new TenantRepository(clock).selectById(dataSource.manager, big);
    expect(tenant?.id).toBe(big);
  });

  it('bit(1)/bool 读成布尔，datetime 按配置时区换算', async () => {
    const { dataSource } = resources;
    const menus = await new PermissionRepository().selectMenusByIds(dataSource.manager, [1n]);
    expect(menus).toHaveLength(1);
    expect(typeof menus[0]?.visible).toBe('boolean');
    const tenantId = await createTenant(dataSource, `it-time-${suffix()}`);
    const tenant = await new TenantRepository(clock).selectById(dataSource.manager, tenantId);
    // 2099-01-01 00:00:00 Asia/Shanghai = 2098-12-31T16:00:00Z
    expect(tenant?.expireTime.toISOString()).toBe('2098-12-31T16:00:00.000Z');
  });

  it('租户作用域：同名用户只在本租户内可见，登录时间写入本地时间', async () => {
    const { dataSource } = resources;
    const tag = suffix();
    const tenantA = await createTenant(dataSource, `it-a-${tag}`);
    const tenantB = await createTenant(dataSource, `it-b-${tag}`);
    const username = `it${tag}`;
    const userA = await createUser(dataSource, tenantA, username, 'pass1234');
    const repository = new UserRepository();
    expect((await repository.selectByUsername(dataSource.manager, TenantScope.of(tenantA), username))?.id).toBe(userA);
    expect(await repository.selectByUsername(dataSource.manager, TenantScope.of(tenantB), username)).toBeNull();
    const now = new Date();
    await repository.updateLogin(dataSource.manager, TenantScope.of(tenantA), userA, '10.0.0.1', null, clock.format(now));
    const rows = await exec<Array<{ login_ip: string; login_date: string }>>(dataSource, 'SELECT login_ip, login_date FROM system_users WHERE id = ?', [
      userA.toString(),
    ]);
    expect(rows[0]?.login_ip).toBe('10.0.0.1');
    const stored = clock.parse(String(rows[0]?.login_date)).getTime();
    // 写入的是秒级的本地时间串；MySQL DATETIME 不带小数秒（与 Java 写 LocalDateTime 一致），PostgreSQL 原样存入
    expect(Math.abs(stored - now.getTime())).toBeLessThanOrEqual(1000);
  });
});
