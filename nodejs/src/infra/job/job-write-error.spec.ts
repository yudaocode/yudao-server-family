import { describe, expect, it } from 'vitest';

import { notWritten } from './job.service.js';

/** 写库失败后是否回读（R1-NEON-05）：数据库服务端返回的错误表示没有写入，其它错误不能确定。 */
describe('notWritten', () => {
  it('MySQL：mysql2 带 errno 与 sqlState、非 fatal 为没有写入；fatal 或缺字段不能确定', () => {
    expect(notWritten({ errno: 1062, sqlState: '23000' })).toBe(true);
    expect(notWritten({ driverError: { errno: 1205, sqlState: 'HY000' } })).toBe(true);
    expect(notWritten({ errno: 1053, sqlState: '08S01', fatal: true })).toBe(false);
    expect(notWritten({ errno: 1062 })).toBe(false);
  });

  it('PostgreSQL：服务端 ErrorResponse（severity + 五位 SQLSTATE）为没有写入；FATAL、PANIC 不能确定', () => {
    expect(notWritten({ driverError: { severity: 'ERROR', code: '23505' } })).toBe(true);
    expect(notWritten({ severity: 'ERROR', code: '40001' })).toBe(true);
    expect(notWritten({ severity: 'FATAL', code: '57P01' })).toBe(false);
    expect(notWritten({ severity: 'PANIC', code: 'XX000' })).toBe(false);
    // SQL Server：级别 20 及以上断开连接，超时没有服务端错误号
    expect(notWritten({ driverError: { code: 'EREQUEST', number: 2627, class: 14 } })).toBe(true);
    expect(notWritten({ code: 'EREQUEST', number: 596, class: 21 })).toBe(false);
    expect(notWritten({ code: 'ETIMEOUT' })).toBe(false);
  });

  it('连接中断等客户端错误不能确定：Node 的 errno 字符串码、没有 severity', () => {
    expect(notWritten(Object.assign(new Error('read ECONNRESET'), { code: 'ECONNRESET', errno: -54 }))).toBe(false);
    expect(notWritten(new Error('Connection terminated unexpectedly'))).toBe(false);
    expect(notWritten(null)).toBe(false);
    expect(notWritten('x')).toBe(false);
  });
});
