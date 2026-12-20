import 'reflect-metadata';

import type { Request } from 'express';
import { describe, expect, it } from 'vitest';

import { ServiceException, SystemError } from '../common/exception/service-exception.js';
import { Field, notNull } from './dto.js';
import { bindJsonBodyWithJavaMap } from './java-map-body.js';
import { initRequestState, type RequestState } from './request-state.js';

class SendReq {
  @Field('long', notNull('用户id不能为空'))
  userId!: bigint | null;

  @Field('any')
  templateParams!: unknown;
}

function fakeRequest(body: string): Request {
  const request = { headers: { 'content-type': 'application/json' } } as unknown as Request;
  initRequestState(request, { body: { bytes: Buffer.from(body, 'utf8'), overflow: false } } as unknown as RequestState);
  return request;
}

function bind(body: string): string {
  try {
    const { dto, map } = bindJsonBodyWithJavaMap(fakeRequest(body), SendReq, 'templateParams');
    return `ok ${String(dto.userId)} ${map.toJson()}`;
  } catch (error) {
    if (error instanceof ServiceException) {
      return `${error.code}:${error.message}`;
    }
    if (error instanceof SystemError) {
      return `system:${error.message}`;
    }
    throw error;
  }
}

describe('bindJsonBodyWithJavaMap', () => {
  it('绑定其它字段并按 LinkedHashMap 读取 Map 成员', () => {
    expect(bind('{"userId":1,"templateParams":{"b":1.0,"2":"x","1":9007199254740991}}')).toBe(
      'ok 1 {"b":1.0,"2":"x","1":"9007199254740991"}',
    );
    expect(bind('{"userId":1}')).toBe('ok 1 null');
    expect(bind('{"userId":1,"templateParams":null}')).toBe('ok 1 null');
  });

  it('Map 成员的类型错误先于字段校验失败（Jackson 反序列化先于 Bean Validation）', () => {
    expect(bind('{"templateParams":"x"}')).toBe('400:请求参数类型错误:templateParams');
    expect(bind('{"templateParams":""}')).toBe('400:请求参数类型错误:');
    expect(bind('{"templateParams":[1]}')).toBe('400:请求参数类型错误:templateParams');
    // 没有 Map 成员的类型错误时，校验失败照常报告
    expect(bind('{"templateParams":{"a":1}}')).toBe('400:请求参数不正确:用户id不能为空');
    expect(bind('{}')).toBe('400:请求参数不正确:用户id不能为空');
  });

  it('其它字段的类型错误、请求体缺失与语法错误按通用绑定', () => {
    expect(bind('{"userId":"abc","templateParams":"x"}')).toBe('400:请求参数类型错误:abc');
    expect(bind('')).toBe('400:请求参数类型错误: request body 缺失');
    expect(bind('{"userId":')).toMatch(/^system:/);
  });

  it('超出 Jackson 读取上限的 Map 成员按系统异常', () => {
    expect(bind(`{"userId":1,"templateParams":{"a":${'['.repeat(1000)}${']'.repeat(1000)}}}`)).toMatch(/^system:/);
    expect(bind(`{"templateParams":{"a":${'['.repeat(1000)}${']'.repeat(1000)}}}`)).toMatch(/^system:/);
  });
});
