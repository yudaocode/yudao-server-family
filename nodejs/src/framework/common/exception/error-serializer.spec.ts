import { QueryFailedError } from 'typeorm';
import { describe, expect, it } from 'vitest';

import { SystemError } from './service-exception.js';
import { decodeJsonBytes } from '../../web/json/json-decode.js';
import { OMITTED_DATABASE_MESSAGE, OMITTED_SYNTAX_MESSAGE, serializeError } from './error-serializer.js';
import { createRootLogger } from '../../config/logger.js';

const SECRET_VALUES = ['secret-user', 'p@ss-secret', '13800000000'];

/** 模拟 mysql2 抛出的错误：消息与 sql 都带着插值后的数据。 */
function mysqlError(): Error {
  const error = new Error("Duplicate entry 'secret-user' for key 'system_users.idx_username'");
  Object.assign(error, {
    code: 'ER_DUP_ENTRY',
    errno: 1062,
    sqlState: '23000',
    sqlMessage: "Duplicate entry 'secret-user' for key 'system_users.idx_username'",
    sql: "INSERT INTO system_users (username, password, mobile) VALUES ('secret-user', 'p@ss-secret', '13800000000')",
  });
  return error;
}

function queryFailed(): QueryFailedError {
  return new QueryFailedError(
    'INSERT INTO system_users (username, password, mobile) VALUES (?, ?, ?)',
    ['secret-user', 'p@ss-secret', '13800000000'],
    mysqlError(),
  );
}

function capture(log: (logger: ReturnType<typeof createRootLogger>) => void): string {
  const lines: string[] = [];
  log(createRootLogger('debug', { write: (line: string) => lines.push(line) }));
  return lines.join('');
}

describe('serializeError', () => {
  it('QueryFailedError 不输出 SQL、绑定值与驱动错误原文，保留错误码', () => {
    const output = capture((logger) => logger.error({ path: '/x', err: queryFailed() }, '系统异常'));
    for (const value of [...SECRET_VALUES, 'INSERT', 'driverError', 'parameters', 'sqlMessage', 'Duplicate entry']) {
      expect(output).not.toContain(value);
    }
    const line = JSON.parse(output) as { err: Record<string, unknown> };
    expect(line.err).toMatchObject({
      type: 'QueryFailedError',
      message: OMITTED_DATABASE_MESSAGE,
      code: 'ER_DUP_ENTRY',
      errno: 1062,
      sqlState: '23000',
    });
    expect(Object.keys(line.err).sort()).toEqual(['code', 'errno', 'message', 'sqlState', 'stack', 'type']);
    expect(line.err.stack).toMatch(/^ {4}at /);
  });

  it('cause 链里的驱动错误同样省略原文', () => {
    const wrapped = new Error('提交失败', { cause: mysqlError() });
    const serialized = serializeError(wrapped);
    expect(serialized.message).toBe('提交失败');
    expect(serialized.cause).toMatchObject({ type: 'Error', message: OMITTED_DATABASE_MESSAGE, code: 'ER_DUP_ENTRY' });
    expect(JSON.stringify(serialized)).not.toMatch(/secret|INSERT/);
  });

  it('普通错误的消息去掉引号里的字面量，多行消息不进入堆栈', () => {
    const error = new Error('bad value \'p@ss-secret\' and "13800000000"\nsecret-user on second line');
    const serialized = serializeError(error);
    expect(serialized.message).toBe('bad value \'?\' and "?"\nsecret-user on second line');
    expect(serialized.stack).not.toContain('secret-user');
    expect(serialized.stack?.split('\n').every((line) => line.startsWith('    at '))).toBe(true);
  });

  it('请求体 JSON 解析错误的原始 cause 不带请求体片段，错误分类保持固定', () => {
    // V8 在值的位置遇到非法字符时，消息带出错位置前后约 10 个字符的原文
    const bodies = [
      '{"password":"p@ss-secret","x":secret-user}',
      // 原文换行后以 at 开头：堆栈第二行变成 `    at secret-"... is not valid JSON`，只按行筛调用帧会漏掉
      '{"username":\n    at secret-user (13800000000)\n}',
    ];
    for (const body of bodies) {
      let caught: unknown;
      try {
        decodeJsonBytes(Buffer.from(body, 'utf8'));
      } catch (error) {
        caught = error;
      }
      expect(caught).toBeInstanceOf(SystemError);
      // 原始 cause 确实带着请求体（以 V8 当前消息为准）
      const raw = (caught as Error).cause as SyntaxError;
      expect(raw).toBeInstanceOf(SyntaxError);
      expect(raw.message).toContain('secret');

      const output = capture((logger) => logger.error({ path: '/admin-api/system/auth/login', err: caught }, '系统异常'));
      expect(output).not.toContain('secret');
      const err = (JSON.parse(output) as { err: { message: string; cause: { type: string; message: string } } }).err;
      expect(err.message).toBe('请求体 JSON 格式不正确');
      expect(err.cause.type).toBe('SyntaxError');
      expect(err.cause.message).toBe(OMITTED_SYNTAX_MESSAGE);
    }
    const positioned = new SyntaxError("Expected ',' or '}' after property value in JSON at position 25 (line 1 column 26)");
    expect(serializeError(positioned).message).toBe(`${OMITTED_SYNTAX_MESSAGE} at position 25 (line 1 column 26)`);
    expect(serializeError(new SyntaxError('Unexpected end of JSON input')).message).toBe('Unexpected end of JSON input');
  });

  it('非 Error 的值只记录类型，不展开字段', () => {
    expect(serializeError({ password: 'p@ss-secret' })).toEqual({ type: 'Object' });
    expect(serializeError('p@ss-secret')).toEqual({ type: 'string' });
    expect(serializeError(null)).toEqual({ type: 'null' });
    const output = capture((logger) => logger.warn({ err: { sql: SECRET_VALUES[0] } }, 'x'));
    expect(output).not.toContain('secret');
  });

  it('cause 有层数上限，AggregateError 只展开前几个', () => {
    let error: Error = new Error('root');
    for (let i = 0; i < 10; i++) {
      error = new Error(`level ${i}`, { cause: error });
    }
    let depth = 0;
    for (let node = serializeError(error).cause; node !== undefined; node = node.cause) {
      depth++;
    }
    expect(depth).toBe(3);
    const aggregate = new AggregateError(
      Array.from({ length: 8 }, (_, i) => new Error(`connect ECONNREFUSED 127.0.0.1:${6000 + i}`)),
      'all failed',
    );
    expect(serializeError(aggregate).errors).toHaveLength(5);
  });
});
