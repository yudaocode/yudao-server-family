import { DataSource } from 'typeorm';
import { describe, expect, it } from 'vitest';

import { SystemError } from '../common/exception/service-exception.js';
import { DataPermissionScope } from './data-permission.js';

// 只生成 SQL，不连接数据库
const dataSource = new DataSource({ type: 'mysql' });

function usersSql(scope: DataPermissionScope): string {
  return scope.users(dataSource.createQueryBuilder().select('u.id').from('system_users', 'u'), 'u').getQuery();
}

function deptSql(scope: DataPermissionScope): string {
  return scope.dept(dataSource.createQueryBuilder().update('system_dept').set({ name: 'x' })).getQuery();
}

describe('DataPermissionScope', () => {
  it('全部数据权限与关闭数据权限不加条件', () => {
    expect(usersSql(DataPermissionScope.of(1n, { all: true, self: true, deptIds: [1n] }))).not.toContain('WHERE');
    expect(usersSql(DataPermissionScope.ignore('测试'))).not.toContain('WHERE');
    expect(() => DataPermissionScope.ignore(' ')).toThrow();
  });

  it('部门与本人取并集；dept 表没有本人列', () => {
    const both = DataPermissionScope.of(7n, { all: false, self: true, deptIds: [100n, 101n] });
    expect(usersSql(both)).toMatch(/WHERE \(u\.dept_id IN \(:\.\.\.dept\d+\) OR u\.id = :user\d+\)/);
    expect(deptSql(both)).toMatch(/WHERE id IN \(:\.\.\.dept\d+\)/);

    const self = DataPermissionScope.of(7n, { all: false, self: true, deptIds: [] });
    expect(usersSql(self)).toMatch(/WHERE u\.id = :user\d+/);
    expect(deptSql(self)).toContain('WHERE 1 = 0');

    const none = DataPermissionScope.of(7n, { all: false, self: false, deptIds: [] });
    expect(usersSql(none)).toContain('WHERE 1 = 0');
  });

  it('部门编号含历史 null：拼条件时系统异常，另有全部数据权限时不拼条件', () => {
    for (const deptIds of [[null], [100n, null]]) {
      for (const self of [true, false]) {
        const scope = DataPermissionScope.of(7n, { all: false, self, deptIds });
        expect(() => usersSql(scope)).toThrow(SystemError);
        expect(() => deptSql(scope)).toThrow(SystemError);
      }
      const all = DataPermissionScope.of(7n, { all: true, self: false, deptIds });
      expect(usersSql(all)).not.toContain('WHERE');
      expect(deptSql(all)).not.toContain('WHERE');
    }
  });

  it('批量删除部门的范围判定', () => {
    const scope = DataPermissionScope.of(7n, { all: false, self: false, deptIds: [100n] });
    expect(scope.allowsDept(100n)).toBe(true);
    expect(scope.allowsDept(101n)).toBe(false);
    expect(scope.allowsNullDept()).toBe(false);
    expect(DataPermissionScope.of(7n, { all: true, self: false, deptIds: [] }).allowsNullDept()).toBe(true);
    expect(DataPermissionScope.ignore('跨租户').allowsDept(999n)).toBe(true);
  });
});
