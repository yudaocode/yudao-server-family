import 'reflect-metadata';

import { describe, expect, it } from 'vitest';

import { ServiceException } from '../../framework/common/exception/service-exception.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { validateDto } from '../../framework/web/binding/dto.js';
import { qrcodeKey, sha256Hex } from './auth-qrcode.service.js';
import { AuthQrcodeConfirmReqVO, AuthQrcodePollReqVO, AuthRegisterReqVO } from './auth.dto.js';

function validationMessage(req: object): string | null {
  try {
    validateDto(req);
    return null;
  } catch (error) {
    if (error instanceof ServiceException) {
      return error.message;
    }
    throw error;
  }
}

function registerReq(values: Partial<AuthRegisterReqVO>): AuthRegisterReqVO {
  return Object.assign(new AuthRegisterReqVO(), { captchaVerification: null, username: 'abcd', nickname: 'n', password: 'pass' }, values);
}

function pollReq(qrcodeId: string | null, secret: string | null): AuthQrcodePollReqVO {
  return Object.assign(new AuthQrcodePollReqVO(), { qrcodeId, secret });
}

describe('扫码登录的键与摘要', () => {
  it('键带租户后缀，忽略租户时不带；摘要同 hutool DigestUtil#sha256Hex', () => {
    const id = '0123456789abcdef0123456789abcdef';
    expect(qrcodeKey(TenantScope.of(7n), id)).toBe(`auth_qrcode:${id}:7`);
    expect(qrcodeKey(TenantScope.ignore('test'), id)).toBe(`auth_qrcode:${id}`);
    expect(sha256Hex('abc')).toBe('ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad');
  });
});

describe('注册与扫码登录的请求校验', () => {
  it('文案与 Java 注解一致', () => {
    const good = '0123456789abcdef0123456789abcdef';
    const thirty = '一二三四五六七八九十'.repeat(3);
    const cases: Array<[object, string | null]> = [
      [registerReq({}), null],
      [registerReq({ username: null }), '请求参数不正确:用户账号不能为空'],
      [registerReq({ username: '   ' }), '请求参数不正确:用户账号不能为空'],
      [registerReq({ username: 'ab1' }), '请求参数不正确:用户账号长度为 4-30 个字符'],
      [registerReq({ username: 'ab_1' }), '请求参数不正确:用户账号由 数字、字母 组成'],
      [registerReq({ nickname: ' ' }), '请求参数不正确:用户昵称不能为空'],
      [registerReq({ nickname: thirty + '一' }), '请求参数不正确:用户昵称长度不能超过 30 个字符'],
      [registerReq({ nickname: thirty }), null],
      [registerReq({ password: '' }), '请求参数不正确:密码不能为空'],
      [registerReq({ password: '12345678901234567' }), '请求参数不正确:密码长度为 4-16 位'],
      [Object.assign(new AuthQrcodeConfirmReqVO(), { qrcodeId: null }), '请求参数不正确:二维码编号不能为空'],
      [Object.assign(new AuthQrcodeConfirmReqVO(), { qrcodeId: good.toUpperCase() }), '请求参数不正确:二维码编号格式不正确'],
      [Object.assign(new AuthQrcodeConfirmReqVO(), { qrcodeId: good }), null],
      [pollReq(null, good), '请求参数不正确:二维码编号不能为空'],
      [pollReq(good, null), '请求参数不正确:领取凭证不能为空'],
      [pollReq(good, `${good}0`), '请求参数不正确:领取凭证格式不正确'],
      [pollReq(good, `${good}\n`), '请求参数不正确:领取凭证格式不正确'],
      [pollReq(good, good), null],
    ];
    for (const [req, message] of cases) {
      expect(validationMessage(req), JSON.stringify(req)).toBe(message);
    }
  });
});
