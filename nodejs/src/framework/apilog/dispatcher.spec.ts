import { describe, expect, it } from 'vitest';

import {
  type AccessLog,
  ApiLogDispatcher,
  type ApiLogWriter,
  boundBytes,
  boundChars,
  boundedAccessLog,
  boundedErrorLog,
  type ErrorLog,
} from './dispatcher.js';

/** 列宽 3 字符（varchar）或 6 字节（text）下的原值与期望，取自 Go 的 boundCases（在真实 MySQL 上核对过）。 */
const BOUND_CASES: Array<[string, string, string]> = [
  ['', '', ''],
  ['abc', 'abc', 'abc'],
  ['abc ', 'abc', 'abc '],
  ['abc   ', 'abc', 'abc   '],
  ['abcdef ', 'abcd', 'abcdef'],
  ['abc x', 'abcx', 'abc x'],
  ['abc\t', 'abc', 'abc\t'],
  ['abc \t\n\v\f\r ', 'abc', 'abc \t\n'],
  ['abcdef\t\n\v\f\r', 'abcd', 'abcdef'],
  ['abc \tx', 'abcx', 'abc \tx'],
  ['abcdef\r\nx', 'abcd', 'abcdefx'],
  ['abc\x1f', 'abc\x1f', 'abc\x1f'],
  ['abcdef\x00', 'abcd', 'abcdef\x00'],
  // U+0085、U+00A0、U+3000、U+1680、U+FEFF 不是 MySQL 认的空白
  ['abc\u0085', 'abc\u0085', 'abc\u0085'],
  ['abc\u00a0', 'abc\u00a0', 'abc\u00a0'],
  ['abcdef\u3000', 'abcd', 'abcdef\u3000'],
  ['abc\u1680', 'abc\u1680', 'abc\u1680'],
  ['abcdef\u1680', 'abcd', 'abcdef\u1680'],
  ['abc\ufeff', 'abc\ufeff', 'abc\ufeff'],
  ['abcdef \ufeff', 'abcd', 'abcdef\ufeff'],
  ['abcdef   x', 'abcd', 'abcdefx'],
  ['中文字 ', '中文字', '中文字'],
  ['中文字\u{1f600}', '中文字\u{1f600}', '中文字'],
  ['ab中文', 'ab中文', 'ab中文'],
  ['abcd中', 'abcd', 'abcd中'],
  ['abcde中', 'abcd', 'abcde中'],
  // 多字节字符恰好写满列宽、超出部分只有空白
  ['中文  ', '中文 ', '中文'],
  ['中文\t\n', '中文\t', '中文'],
  // 落单的代理项按 Connector/J 的写入结果换成 ?
  ['a\ud800', 'a?', 'a?'],
];

describe('boundChars、boundBytes', () => {
  it.each(BOUND_CASES)('%j', (raw, chars, bytes) => {
    expect(boundChars(raw, 3)).toBe(chars);
    expect(boundBytes(raw, 6)).toBe(bytes);
  });
});

const ACCESS: AccessLog = {
  traceId: '',
  userId: 1n,
  userType: 2,
  applicationName: 'yudao-server',
  requestMethod: 'GET',
  requestUrl: '/admin-api/x',
  requestParams: 'p'.repeat(9000),
  userIp: '1'.repeat(60),
  userAgent: 'ua',
  operateModule: null,
  operateName: null,
  operateType: null,
  beginTime: new Date(0),
  endTime: new Date(1),
  duration: 1,
  resultCode: 0,
  resultMsg: 'm'.repeat(600),
  tenantId: 0n,
};

const ERROR: ErrorLog = {
  traceId: '',
  userId: 0n,
  userType: 2,
  applicationName: 'yudao-server',
  requestMethod: 'GET',
  requestUrl: '/admin-api/x',
  requestParams: 'q'.repeat(8001),
  userIp: '127.0.0.1',
  userAgent: 'ua',
  exceptionTime: new Date(0),
  exceptionName: 'n'.repeat(200),
  exceptionMessage: 'x'.repeat(70000),
  exceptionRootCauseMessage: 'r',
  exceptionStackTrace: 's',
  exceptionClassName: 'C',
  exceptionFileName: 'f.js',
  exceptionMethodName: 'm',
  exceptionLineNumber: 1,
  operator: null,
  tenantId: 1n,
};

describe('入队前的截断', () => {
  it('访问日志：request_params 截到 8000、result_msg 截到 512，超宽的 user_ip 留一个超出字符', () => {
    const bounded = boundedAccessLog(ACCESS);
    expect(bounded.requestParams).toBe(`${'p'.repeat(7997)}...`);
    expect(bounded.resultMsg).toBe(`${'m'.repeat(509)}...`);
    expect(bounded.userIp).toBe('1'.repeat(51));
    expect(boundedAccessLog({ ...ACCESS, requestParams: null }).requestParams).toBeNull();
  });

  it('错误日志：request_params 截到 8000，exception_name 与 text 列按列宽留一个超出字符', () => {
    const bounded = boundedErrorLog(ERROR);
    expect(bounded.requestParams).toBe(`${'q'.repeat(7997)}...`);
    expect(bounded.exceptionName).toBe('n'.repeat(129));
    expect(bounded.exceptionMessage).toBe('x'.repeat(65536));
  });
});

function deferred(): { promise: Promise<void>; resolve: () => void } {
  let resolve!: () => void;
  const promise = new Promise<void>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

describe('ApiLogDispatcher', () => {
  it('并发上限、队列满时丢弃、写入失败不抛出，close 等待写完', async () => {
    const gate = deferred();
    const written: string[] = [];
    let active = 0;
    let peak = 0;
    const writer: ApiLogWriter = {
      async createAccessLog(log) {
        active++;
        peak = Math.max(peak, active);
        await gate.promise;
        active--;
        if (log.requestUrl === '/fail') {
          throw new Error('写库失败');
        }
        written.push(log.requestUrl);
      },
      createErrorLog(log) {
        written.push(`error ${log.requestUrl}`);
        return Promise.resolve();
      },
    };
    // 并发 2、排队上限 3：/a、/fail 立即执行，/b、/c、/d 排队，之后的访问日志与错误日志都因队列满被丢弃
    const dispatcher = new ApiLogDispatcher(writer, 2, 3);
    for (const url of ['/a', '/fail', '/b', '/c', '/d', '/dropped']) {
      dispatcher.submitAccess({ ...ACCESS, requestUrl: url });
    }
    dispatcher.submitError({ ...ERROR, requestUrl: '/e' });
    const closing = dispatcher.close(5000);
    dispatcher.submitAccess({ ...ACCESS, requestUrl: '/after-close' });
    gate.resolve();
    await closing;
    expect(peak).toBe(2);
    expect(written.sort()).toEqual(['/a', '/b', '/c', '/d']);
  });

  it('close 超时后返回', async () => {
    const writer: ApiLogWriter = {
      createAccessLog: () => new Promise<void>(() => undefined),
      createErrorLog: () => Promise.resolve(),
    };
    const dispatcher = new ApiLogDispatcher(writer);
    dispatcher.submitAccess(ACCESS);
    await dispatcher.close(10);
  });

  it('停机钩子是 onApplicationShutdown（Nest 关闭 HTTP 服务之后），不用更早的 beforeApplicationShutdown、onModuleDestroy', async () => {
    const hooks = ApiLogDispatcher.prototype as unknown as Record<string, unknown>;
    expect(typeof hooks.onApplicationShutdown).toBe('function');
    expect(hooks.beforeApplicationShutdown).toBeUndefined();
    expect(hooks.onModuleDestroy).toBeUndefined();
    const written: string[] = [];
    const dispatcher = new ApiLogDispatcher({
      createAccessLog: (log) => {
        written.push(log.requestUrl);
        return Promise.resolve();
      },
      createErrorLog: () => Promise.resolve(),
    });
    dispatcher.submitAccess(ACCESS);
    await dispatcher.onApplicationShutdown();
    dispatcher.submitAccess({ ...ACCESS, requestUrl: '/after-shutdown' });
    expect(written).toEqual([ACCESS.requestUrl]);
  });
});
