import 'reflect-metadata';

import { describe, expect, it } from 'vitest';

import type { ServiceException } from '../../framework/common/exception/service-exception.js';
import { toJacksonJson } from '../../framework/web/json/json-response.js';
import { registeredRoutes } from '../../framework/web/route.js';
import { validateDto } from '../../framework/web/binding/dto.js';
import { messageResp, NotifyTemplateSaveReqVO, NotifyTemplateSendReqVO, templateResp } from './notify.dto.js';
import { Tables } from '../entity/tables.js';
import { ErrorCodes } from '../enums/error-code.js';
import { SYSTEM_SCHEMA } from '../schema.js';
// 导入控制器即登记路由
import './notify-message.controller.js';
import './notify-template.controller.js';

function message(fn: () => void): string {
  try {
    fn();
  } catch (error) {
    return (error as ServiceException).message;
  }
  return 'ok';
}

function saveReq(overrides: Partial<Record<keyof NotifyTemplateSaveReqVO, unknown>> = {}): NotifyTemplateSaveReqVO {
  return Object.assign(new NotifyTemplateSaveReqVO(), {
    id: null,
    name: '模板',
    code: 'code',
    type: 1,
    nickname: '昵称',
    content: '内容 {a}',
    status: 0,
    remark: null,
    ...overrides,
  });
}

describe('站内信路由（对照 NotifyTemplateController、NotifyMessageController）', () => {
  it('方法、路径与权限码', () => {
    const routes = registeredRoutes()
      .filter((route) => route.path.startsWith('/admin-api/system/notify-'))
      .map((route) => `${route.method} ${route.path.replace('/admin-api', '')} ${(route.access.permissions ?? []).join(',') || '-'}`)
      .sort();
    expect(routes).toEqual(
      [
        'POST /system/notify-template/create system:notify-template:create',
        'PUT /system/notify-template/update system:notify-template:update',
        'DELETE /system/notify-template/delete system:notify-template:delete',
        'DELETE /system/notify-template/delete-list system:notify-template:delete',
        'GET /system/notify-template/get system:notify-template:query',
        'GET /system/notify-template/page system:notify-template:query',
        'GET /system/notify-template/list-all-simple -',
        'GET /system/notify-template/simple-list -',
        'POST /system/notify-template/send-notify system:notify-template:send-notify',
        'GET /system/notify-message/get system:notify-message:query',
        'GET /system/notify-message/page system:notify-message:query',
        'GET /system/notify-message/my-page -',
        'PUT /system/notify-message/update-read -',
        'PUT /system/notify-message/update-all-read -',
        'GET /system/notify-message/get-unread-list -',
        'GET /system/notify-message/get-unread-count -',
      ].sort(),
    );
  });

  it('没有路由忽略租户（@TenantIgnore 在 NotifyTemplateDO 上，不在控制器方法上）', () => {
    const routes = registeredRoutes().filter((route) => route.path.startsWith('/admin-api/system/notify-'));
    expect(routes.every((route) => route.access.tenantIgnore !== true && route.access.permitAll !== true)).toBe(true);
  });
});

describe('NotifyTemplateSaveReqVO 校验（文案取自 Java VO）', () => {
  it('通过', () => {
    expect(message(() => validateDto(saveReq()))).toBe('ok');
    // @NotNull 的 code 允许空串，remark 不校验
    expect(message(() => validateDto(saveReq({ code: '', remark: 'x' })))).toBe('ok');
  });

  it('各字段', () => {
    expect(message(() => validateDto(saveReq({ name: null })))).toBe('请求参数不正确:模版名称不能为空');
    expect(message(() => validateDto(saveReq({ name: '' })))).toBe('请求参数不正确:模版名称不能为空');
    expect(message(() => validateDto(saveReq({ code: null })))).toBe('请求参数不正确:模版编码不能为空');
    expect(message(() => validateDto(saveReq({ type: null })))).toBe('请求参数不正确:模版类型不能为空');
    expect(message(() => validateDto(saveReq({ nickname: '' })))).toBe('请求参数不正确:发送人名称不能为空');
    expect(message(() => validateDto(saveReq({ content: null })))).toBe('请求参数不正确:模版内容不能为空');
    expect(message(() => validateDto(saveReq({ status: null })))).toBe('请求参数不正确:状态不能为空');
    expect(message(() => validateDto(saveReq({ status: 2 })))).toBe('请求参数不正确:状态必须是 [0, 1]');
  });

  it('NotifyTemplateSendReqVO', () => {
    const send = (overrides: Record<string, unknown>): NotifyTemplateSendReqVO =>
      Object.assign(new NotifyTemplateSendReqVO(), { userId: 1n, userType: 2, templateCode: 'c', templateParams: null, ...overrides });
    expect(message(() => validateDto(send({})))).toBe('ok');
    expect(message(() => validateDto(send({ userId: null })))).toBe('请求参数不正确:用户id不能为空');
    expect(message(() => validateDto(send({ userType: null })))).toBe('请求参数不正确:用户类型不能为空');
    expect(message(() => validateDto(send({ templateCode: '' })))).toBe('请求参数不正确:模板编码不能为空');
  });
});

describe('响应与错误码', () => {
  const createTime = new Date(1_700_000_000_000);

  it('NotifyTemplateRespVO：params 按 List<String> 读出，null 成员保留，字段顺序同 Java', () => {
    const resp = templateResp({
      id: 1n,
      name: 'n',
      code: 'c',
      type: 1,
      nickname: 'nick',
      content: 'x',
      params: '["a",null,1]',
      status: 0,
      remark: null,
      createTime,
    });
    expect(Object.keys(resp)).toEqual(['id', 'name', 'code', 'type', 'nickname', 'content', 'params', 'status', 'remark', 'createTime']);
    expect(resp.params).toEqual(['a', null, '1']);
    expect(() => templateResp({ ...resp, params: '{"a":1}' })).toThrow();
  });

  it('NotifyMessageRespVO：templateParams 读回后按 Jackson 写出', () => {
    const resp = messageResp({
      id: 2n,
      userId: 1n,
      userType: 2,
      templateId: 3n,
      templateCode: 'c',
      templateNickname: 'nick',
      templateContent: '内容',
      templateType: 1,
      templateParams: '{"b":1.0,"1":"x","id":9007199254740991}',
      readStatus: false,
      readTime: null,
      createTime,
    });
    expect(Object.keys(resp)).toEqual([
      'id',
      'userId',
      'userType',
      'templateId',
      'templateCode',
      'templateNickname',
      'templateContent',
      'templateType',
      'templateParams',
      'readStatus',
      'readTime',
      'createTime',
    ]);
    expect(toJacksonJson(resp)).toBe(
      '{"id":2,"userId":1,"userType":2,"templateId":3,"templateCode":"c","templateNickname":"nick","templateContent":"内容","templateType":1,' +
        '"templateParams":{"b":1.0,"1":"x","id":"9007199254740991"},"readStatus":false,"readTime":null,"createTime":1700000000000}',
    );
    expect(() => messageResp({ ...resp, templateParams: '[1]' })).toThrow();
    expect(toJacksonJson(messageResp({ ...resp, templateParams: null }))).toContain('"templateParams":null');
  });

  it('错误码同 Java ErrorCodeConstants', () => {
    expect(ErrorCodes).toMatchObject({
      NOTIFY_TEMPLATE_NOT_EXISTS: { code: 1_002_026_000, msg: '站内信模版不存在' },
      NOTIFY_TEMPLATE_CODE_DUPLICATE: { code: 1_002_026_001, msg: '已经存在编码为【{}】的站内信模板' },
      NOTIFY_SEND_TEMPLATE_PARAM_MISS: { code: 1_002_028_000, msg: '模板参数({})缺失' },
    });
  });

  it('表结构要求：模板表没有 tenant_id，消息表有', () => {
    expect(SYSTEM_SCHEMA[Tables.NOTIFY_TEMPLATE]).not.toContain('tenant_id');
    expect(SYSTEM_SCHEMA[Tables.NOTIFY_MESSAGE]).toContain('tenant_id');
  });
});
