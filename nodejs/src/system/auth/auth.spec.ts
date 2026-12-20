import 'reflect-metadata';

import { describe, expect, it } from 'vitest';

import { ServiceException } from '../../framework/common/exception/service-exception.js';
import { validateDto } from '../../framework/web/binding/dto.js';
import type { Menu } from '../entity/tables.js';
import { filterDisableMenus } from '../permission/permission.service.js';
import { AuthLoginReqVO } from './auth.dto.js';
import { buildMenuTree } from './auth.service.js';

function loginReq(values: Partial<AuthLoginReqVO>): AuthLoginReqVO {
  const req = new AuthLoginReqVO();
  req.captchaVerification = null;
  req.username = 'admin';
  req.password = 'admin123';
  req.socialType = null;
  req.socialCode = null;
  req.socialState = null;
  return Object.assign(req, values);
}

function validationMessage(req: AuthLoginReqVO): string | null {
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

describe('AuthLoginReqVO 校验', () => {
  it('文案与 Java 注解一致', () => {
    expect(validationMessage(loginReq({}))).toBeNull();
    expect(validationMessage(loginReq({ username: null }))).toBe('请求参数不正确:登录账号不能为空');
    expect(validationMessage(loginReq({ username: '' }))).toBe('请求参数不正确:登录账号不能为空');
    expect(validationMessage(loginReq({ username: 'abc' }))).toBe('请求参数不正确:账号长度为 4-30 位');
    expect(validationMessage(loginReq({ username: 'ad-min' }))).toBe('请求参数不正确:账号格式为数字以及字母');
    expect(validationMessage(loginReq({ password: '123' }))).toBe('请求参数不正确:密码长度为 4-16 位');
    expect(validationMessage(loginReq({ socialType: 11 }))).toBe(
      '请求参数不正确:必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]',
    );
    expect(validationMessage(loginReq({ socialType: 10 }))).toBe('请求参数不正确:授权码不能为空');
    expect(validationMessage(loginReq({ socialType: 10, socialCode: 'c' }))).toBe('请求参数不正确:授权 state 不能为空');
    // 授权码与 state 的长度（同 Go 的额外限制，按字符计）
    expect(validationMessage(loginReq({ socialType: 20, socialCode: '中'.repeat(256), socialState: 's'.repeat(256) }))).toBeNull();
    expect(validationMessage(loginReq({ socialType: 20, socialCode: 'c'.repeat(257), socialState: 's' }))).toBe(
      '请求参数不正确:授权码长度不能超过 256 个字符',
    );
    expect(validationMessage(loginReq({ socialType: 20, socialCode: 'c', socialState: 's'.repeat(257) }))).toBe(
      '请求参数不正确:state 长度不能超过 256 个字符',
    );
  });
});

function menu(id: number, parentId: number, values: Partial<Menu> = {}): Menu {
  return {
    id: BigInt(id),
    name: `m${id}`,
    permission: `p${id}`,
    type: 2,
    sort: id,
    parentId: BigInt(parentId),
    path: null,
    icon: null,
    component: null,
    componentName: null,
    status: 0,
    visible: true,
    keepAlive: true,
    alwaysShow: true,
    ...values,
  };
}

describe('菜单', () => {
  it('filterDisableMenus 剔除禁用菜单及其子孙、父菜单缺失的菜单', () => {
    const menus = [menu(1, 0), menu(2, 1, { status: 1 }), menu(3, 2), menu(4, 99), menu(5, 1)];
    expect(filterDisableMenus(menus).map((item) => item.id)).toEqual([1n, 5n]);
  });

  it('buildMenuTree 去掉按钮、按 sort 排序、没有子菜单时 children 为 null', () => {
    const tree = buildMenuTree([
      menu(1, 0, { sort: 2 }),
      menu(2, 0, { sort: 1 }),
      menu(3, 1),
      menu(4, 1, { type: 3 }),
      menu(5, 77),
    ]);
    expect(tree.map((item) => item.id)).toEqual([2n, 1n]);
    expect(tree[0]?.children).toBeNull();
    expect(tree[1]?.children?.map((item) => item.id)).toEqual([3n]);
  });
});
