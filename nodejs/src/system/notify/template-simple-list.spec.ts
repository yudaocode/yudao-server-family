import 'reflect-metadata';

import { describe, expect, it } from 'vitest';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import type { WebContext } from '../../framework/web/web-context.js';
import { MailTemplateController } from '../mail/mail.controller.js';
import { SmsTemplateController } from '../sms/sms.controller.js';
import { NotifyTemplateController } from './notify-template.controller.js';

const ctx = { authorize: () => Promise.resolve() } as unknown as WebContext;
const row = (id: bigint, params: string | null) => ({ id, name: `名${id}`, code: `c${id}`, params });

/** 三种模板的 params 都是 autoResultMap + JacksonTypeHandler，Java 的精简列表读整行。 */
const simpleLists = {
  站内信: (rows: unknown[]) =>
    new NotifyTemplateController({ getNotifyTemplateListByStatus: () => Promise.resolve(rows) } as never, {} as never).getSimpleNotifyTemplateList(ctx),
  短信: (rows: unknown[]) =>
    new SmsTemplateController({ getSmsTemplateListByStatus: () => Promise.resolve(rows) } as never, {} as never, {} as never).getSimpleSmsTemplateList(ctx),
  邮件: (rows: unknown[]) =>
    new MailTemplateController({ getMailTemplateListByStatus: () => Promise.resolve(rows) } as never, {} as never).getSimpleMailTemplateList(ctx),
};

describe('模板精简列表的 params 列', () => {
  for (const [name, list] of Object.entries(simpleLists)) {
    it(`${name}：只返回编号、名称、编码；空串、NULL、数组照常`, async () => {
      const result = await list([row(1n, '["a"]'), row(2n, null), row(3n, ''), row(4n, '[]')]);
      expect(result.data).toEqual([1n, 2n, 3n, 4n].map((id) => ({ id, name: `名${id}`, code: `c${id}` })));
    });

    it(`${name}：任何一行解析不了都失败`, async () => {
      for (const params of ['[{}]', '{"a":1}']) {
        await expect(list([row(1n, '["a"]'), row(2n, params)])).rejects.toBeInstanceOf(SystemError);
      }
      await expect(list([row(1n, 'x')])).rejects.toThrow();
    });
  }
});
