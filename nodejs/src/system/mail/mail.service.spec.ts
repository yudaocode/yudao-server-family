import { readFileSync } from 'node:fs';
import net from 'node:net';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import type { DataSource } from 'typeorm';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ZoneClock } from '../../framework/db/zone-clock.js';
import { ServiceException } from '../../framework/common/exception/service-exception.js';
import { JavaValue, parseJavaJson } from '../../framework/common/util/json/json-value.js';
import { isHutoolEmail } from './mail-email.js';
import { decodeMailTemplateParams, splitMails } from './mail.dto.js';
import type { MailAccount, MailRepository, MailTemplate } from './mail.repository.js';
import { formatMailTitle, MailService, MailSet, parseTitleAndContentParams, smtpAccountOf, validateTemplateParams } from './mail.service.js';
import { MailSendStatus } from '../enums/mail-send-status.js';
import { MAX_SEND_DURATION_MS } from './smtp/smtp.js';

const here = path.dirname(fileURLToPath(import.meta.url));

/** 还原探针输入：`\uXXXX` 为一个 UTF-16 码元（样本里没有代理对）。 */
function unescapeProbe(text: string): string {
  return text.replace(/\\u([0-9a-fA-F]{4})/g, (_, hex: string) => String.fromCharCode(parseInt(hex, 16)));
}

function template(params: string | null): MailTemplate {
  return {
    id: 7n,
    name: 'n',
    code: 'tpl',
    accountId: 1n,
    nickname: null,
    title: 't',
    content: 'c',
    params,
    status: 0,
    remark: null,
    createTime: new Date(0),
  };
}

function messageOf(work: () => unknown): string {
  try {
    work();
  } catch (error) {
    return error instanceof ServiceException ? `${error.code}:${error.message}` : `system:${(error as Error).message}`;
  }
  return 'ok';
}

describe('isHutoolEmail', () => {
  it('与 Hutool 5.8.48 Validator.isEmail 实跑结果一致（testdata/hutool_is_email.tsv）', () => {
    const lines = readFileSync(path.join(here, 'testdata/hutool_is_email.tsv'), 'utf8').split('\n').filter((line) => line !== '');
    let valid = 0;
    const mismatches: string[] = [];
    for (const line of lines) {
      const tab = line.indexOf('\t');
      expect(tab).toBeGreaterThan(0);
      const want = line.slice(0, tab);
      const value = unescapeProbe(line.slice(tab + 1));
      if (String(isHutoolEmail(value)) !== want) {
        mismatches.push(`${JSON.stringify(value)} 期望 ${want}`);
      }
      if (want === 'true') {
        valid++;
      }
    }
    expect(mismatches).toEqual([]);
    expect([lines.length, valid]).toEqual([5039, 279]);
  });
});

describe('邮件的纯函数', () => {
  it('splitMails 按逗号拆分、按 Hutool 去空白并丢弃空项', () => {
    expect(splitMails(' a@b.c ,,\u3000x@y.z ,')).toEqual(['a@b.c', 'x@y.z']);
    expect(splitMails('')).toEqual([]);
    expect(splitMails(null)).toBeNull();
    // U+200C、U+180E 按 hutool CharUtil.isBlankChar 去掉；U+0085、U+200B 不算空白
    expect(splitMails('\u200c\u180ea@b.c\u200c,\u0085p@q.r\u200b')).toEqual(['a@b.c', '\u0085p@q.r\u200b']);
  });

  it('参数名取标题（可重复）再接内容里标题没有的', () => {
    expect(parseTitleAndContentParams('{a}{b}{a}', '{c}{b}{c}{d}')).toEqual(['a', 'b', 'a', 'c', 'd']);
  });

  it('标题依次反转义 HTML 实体', () => {
    expect(formatMailTitle('&amp;lt;b&gt;&nbsp;&#39;&quot;', parseJavaJson('{}'))).toBe('<b> \'"');
    expect(formatMailTitle('你好 {name} &amp;lt;', parseJavaJson('{"name":"张三"}'))).toBe('你好 张三 <');
    expect(formatMailTitle('', JavaValue.NULL)).toBe('');
  });

  it('模板参数校验：缺失、null 键与 null 参数', () => {
    expect(messageOf(() => validateTemplateParams(template('["a","b"]'), parseJavaJson('{"a":1,"b":"x"}')))).toBe('ok');
    expect(messageOf(() => validateTemplateParams(template('["a","b"]'), parseJavaJson('{"a":1,"b":null}')))).toBe(
      '1002025000:模板参数(b)缺失',
    );
    expect(messageOf(() => validateTemplateParams(template('[null]'), parseJavaJson('{}')))).toBe('1002025000:模板参数(null)缺失');
    expect(messageOf(() => validateTemplateParams(template('["a"]'), JavaValue.NULL))).toMatch(/^system:/);
    expect(messageOf(() => validateTemplateParams(template(null), parseJavaJson('{}')))).toMatch(/^system:/);
    expect(messageOf(() => validateTemplateParams(template('[]'), JavaValue.NULL))).toBe('ok');
  });

  it('收件人集合保持顺序、去重并丢弃非法地址', () => {
    const set = new MailSet();
    set.add(null);
    set.add('me@example.com');
    set.addAll(['to@example.com', 'me@example.com', 'bad', null, 'a@b', 'to@example.com']);
    expect(set.list).toEqual(['me@example.com', 'to@example.com']);
  });

  it('日志的模板参数：空白文本为 null，不是对象时报错', () => {
    expect(decodeMailTemplateParams(null).isNull).toBe(true);
    expect(decodeMailTemplateParams(' \n').isNull).toBe(true);
    expect(decodeMailTemplateParams('{"b":1,"a":2}').keys()).toEqual(['b', 'a']);
    expect(() => decodeMailTemplateParams('[1]')).toThrow('不是 JSON 对象');
  });

  it('用户名、主机按 StrUtil.isBlank 判空后回退到发件邮箱', () => {
    const account: MailAccount = {
      id: 1n,
      mail: 'sender@example.com',
      username: ' \u3000',
      password: 'p',
      host: '\u00a0',
      port: 25,
      sslEnable: false,
      starttlsEnable: true,
      timeout: 100,
      createTime: new Date(0),
    };
    expect(smtpAccountOf(account)).toEqual({
      host: 'smtp.example.com',
      port: 25,
      username: 'sender@example.com',
      password: 'p',
      ssl: false,
      startTls: true,
      timeoutMillis: 100,
    });
    const named = smtpAccountOf({ ...account, username: 'u\u200b', host: 'mail.example.com' });
    expect([named.username, named.host]).toEqual(['u\u200b', 'mail.example.com']);
  });

  it('端口 -1 用默认端口：25，开启 SSL 时 465；其它越界端口原样保留，由连接阶段报失败', () => {
    const portOf = (port: number, sslEnable: boolean): number =>
      smtpAccountOf({
        id: 1n,
        mail: 'sender@example.com',
        username: 'u',
        password: 'p',
        host: 'mail.example.com',
        port,
        sslEnable,
        starttlsEnable: true,
        timeout: 100,
        createTime: new Date(0),
      }).port;
    expect([portOf(-1, false), portOf(-1, true)]).toEqual([25, 465]);
    expect([portOf(-2, false), portOf(0, false), portOf(70000, true)]).toEqual([-2, 0, 70000]);
  });
});

describe('MailService 后台发送', () => {
  // 假时钟用例失败或超时时 finally 不一定执行，这里兜底恢复
  afterEach(() => {
    vi.useRealTimers();
  });

  function service(): MailService {
    return new MailService({} as DataSource, {} as MailRepository, {} as ZoneClock, {});
  }

  it('只在开启的模板写入日志成功后发布一次发送事件', async () => {
    const account = { id: 1n, mail: 'sender@example.com' };
    const selectAccount = vi.fn().mockResolvedValueOnce(account).mockResolvedValueOnce(null).mockResolvedValue(account);
    const selectTemplateByCode = vi.fn().mockResolvedValue(template('[]'));
    const insertLog = vi.fn().mockResolvedValue(5n);
    const repository = { selectAccount, selectTemplateByCode, insertLog } as unknown as MailRepository;
    const mail = new MailService({ manager: {} } as DataSource, repository, new ZoneClock('Asia/Shanghai'), {});
    const send = () => mail.sendSingleMail(9n, ['to@example.com'], [], [], null, null, null, 'tpl', parseJavaJson('{}'));
    // 消费者重读账号时已删除，发送请求仍返回日志编号。
    expect(await send()).toBe(5n);
    expect(await mail.waitIdle(1000)).toBe(true);
    expect(selectAccount).toHaveBeenCalledTimes(2);
    selectTemplateByCode.mockResolvedValueOnce({ ...template('[]'), status: 1 });
    expect(await send()).toBe(5n);
    insertLog.mockRejectedValueOnce(new Error('insert failed'));
    await expect(send()).rejects.toThrow('insert failed');
    expect(await mail.waitIdle(1000)).toBe(true);
    expect(selectAccount).toHaveBeenCalledTimes(4);
  });

  it('后台发送抛错只记日志，等待照常结束', async () => {
    const mail = service();
    mail.runBackground(1n, () => Promise.reject(new Error('boom')));
    expect(await mail.waitIdle(1000)).toBe(true);
  });

  it('库里账号 timeout 超过 10 分钟：后台发送在 10 分钟到期，写 FAILURE 与整体超时原因并关闭连接（假时钟）', async () => {
    // 只接受连接、不发问候语的服务端
    const sockets = new Set<net.Socket>();
    const server = net.createServer((socket) => {
      sockets.add(socket);
      socket.on('close', () => sockets.delete(socket));
      socket.on('error', () => undefined);
    });
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
    const port = (server.address() as net.AddressInfo).port;
    const account: MailAccount = {
      id: 1n,
      mail: 'sender@example.com',
      username: 'u',
      password: 'p',
      host: '127.0.0.1',
      port,
      sslEnable: false,
      starttlsEnable: false,
      timeout: 2_147_483_647,
      createTime: new Date(0),
    };
    const updates: Array<{ id: bigint; values: Record<string, unknown> }> = [];
    const repository = {
      selectAccount: () => Promise.resolve(account),
      updateLog: (_manager: unknown, id: bigint, values: Record<string, unknown>) => {
        updates.push({ id, values });
        return Promise.resolve(1);
      },
    } as unknown as MailRepository;
    const mail = new MailService({ manager: {} } as DataSource, repository, new ZoneClock('Asia/Shanghai'), { localName: 'test' });
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    try {
      const sending = (
        mail as unknown as { doSendMail(signal: AbortSignal, operator: bigint | null, message: unknown): Promise<void> }
      ).doSendMail(new AbortController().signal, 9n, {
        logId: 5n,
        accountId: 1n,
        nickname: null,
        title: 't',
        content: '<p>c</p>',
        to: ['to@example.com'],
        cc: [],
        bcc: [],
      });
      await vi.waitFor(() => expect(sockets.size).toBe(1), { timeout: 10_000 });
      await vi.advanceTimersByTimeAsync(MAX_SEND_DURATION_MS - 2_000);
      expect(updates).toEqual([]);
      await vi.advanceTimersByTimeAsync(2_000);
      await vi.waitFor(() => expect(updates).toHaveLength(1), { timeout: 5_000 });
      await sending;
      expect(updates.map(({ id, values }) => [id, values.send_status, values.send_exception, values.updater])).toEqual([
        [5n, MailSendStatus.FAILURE, `SMTP 连接超时（整体超过 ${MAX_SEND_DURATION_MS} 毫秒）`, '9'],
      ]);
      await vi.waitFor(() => expect(sockets.size).toBe(0), { timeout: 5_000 });
    } finally {
      vi.useRealTimers();
      server.close();
    }
  }, 30_000);

  it('停止服务时超时取消仍在进行的发送', async () => {
    const mail = service();
    let canceled = false;
    mail.runBackground(2n, (signal) => {
      expect(signal.aborted).toBe(false);
      return new Promise<void>((resolve) => {
        const timer = setTimeout(resolve, 5000);
        signal.addEventListener('abort', () => {
          canceled = true;
          clearTimeout(timer);
          resolve();
        });
      });
    });
    const start = Date.now();
    expect(await mail.stop(200)).toBe(false);
    expect(canceled).toBe(true);
    expect(Date.now() - start).toBeLessThan(2000);
    expect(await mail.waitIdle(100)).toBe(true);
  });
});
