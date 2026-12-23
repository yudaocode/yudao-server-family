import { describe, expect, it } from 'vitest';

import { ZoneClock } from '../../framework/db/zone-clock.js';
import { MenuType } from '../enums/index.js';
import { MenuSaveVO } from './menu.dto.js';
import { MenuService } from './menu.service.js';

describe('MenuServiceImpl#validateMenuComponentName', () => {
  it('组件名按 StrUtil.isBlank 判断：U+2800 算空白，不查重', async () => {
    const service = new (MenuService as unknown as new (...args: unknown[]) => MenuService)(
      { manager: {} },
      {
        selectOne: (_m: unknown, _clock: unknown, where: object) => Promise.resolve('component_name' in where ? { id: 5n } : null),
        insert: () => Promise.resolve(9n),
      },
      {},
      new ZoneClock('Asia/Shanghai'),
    );
    const req = Object.assign(new MenuSaveVO(), {
      id: null, name: '菜单', permission: null, type: MenuType.MENU, sort: 1, parentId: 0n, path: null, icon: null, component: null,
      componentName: '\u2800', status: 0, visible: null, keepAlive: null, alwaysShow: null,
    });
    expect(await service.createMenu(1n, req)).toBe(9n);
  });
});
