/**
 * Java 的 selectOne 查到多行时抛 TooManyResultsException，按系统异常返回。这些表没有对应的唯一索引，库里可能已有重复行。
 * 查询由真实的 TypeORM 生成（不连库），只替换执行结果，因此也核对了每条查询至少取 2 行。
 */
import { DataSource, type EntityManager } from 'typeorm';
import { describe, expect, it, vi } from 'vitest';

import { ServiceException, SystemError } from '../framework/common/exception/service-exception.js';
import { DataPermissionScope } from '../framework/datapermission/data-permission.js';
import { ZoneClock } from '../framework/db/zone-clock.js';
import { TenantScope } from '../framework/tenant/tenant-scope.js';
import { DeptRepository } from './dept/dept.repository.js';
import { DictRepository } from './dict/dict.repository.js';
import { MenuRepository } from './menu/menu.repository.js';
import { NotifyTemplateRepository } from './notify/notify-template.repository.js';
import { NotifyTemplateService } from './notify/notify-template.service.js';
import type { NotifyTemplateSaveReqVO } from './notify/notify.dto.js';
import { OAuth2ClientRepository } from './oauth2/oauth2-client.repository.js';
import { OAuth2ClientService } from './oauth2/oauth2-client.service.js';
import type { OAuth2ClientSaveReqVO } from './oauth2/oauth2.dto.js';
import { PostRepository } from './post/post.repository.js';
import { RoleRepository } from './role/role.repository.js';
import { SocialRepository } from './social/social.repository.js';
import { AdminUserRepository } from './user/admin-user.repository.js';

const clock = new ZoneClock('Asia/Shanghai');
const tenant = TenantScope.of(1n);
const everyone = DataPermissionScope.ignore('单测');

/** 任何列都有值的一行。 */
function row(id: string): Record<string, unknown> {
  const values: Record<string, unknown> = {
    id,
    status: 0,
    visible: 1,
    keep_alive: 1,
    always_show: 1,
    post_ids: null,
    data_scope_dept_ids: null,
    login_date: null,
    create_time: '2026-01-01 00:00:00',
    update_time: '2026-01-01 00:00:00',
  };
  return new Proxy(values, { get: (target, key) => (key in target ? target[key as string] : '1') });
}

/** 库里有 count 行匹配；按语句里的 LIMIT 返回。 */
function database(count: number): { dataSource: DataSource; manager: EntityManager } {
  const dataSource = new DataSource({ type: 'mysql', entities: [] });
  const all = Array.from({ length: count }, (_, index) => row(String(index + 1)));
  vi.spyOn(dataSource, 'createQueryRunner').mockImplementation(
    () =>
      ({
        connection: dataSource,
        isReleased: false,
        query: (sql: string) => Promise.resolve({ records: all.slice(0, Number(/LIMIT (\d+)/.exec(sql)?.[1] ?? count)) }),
        release: () => Promise.resolve(),
      }) as unknown as ReturnType<DataSource['createQueryRunner']>,
  );
  return { dataSource, manager: dataSource.manager };
}

const queries: Record<string, (manager: EntityManager) => Promise<unknown>> = {
  'OAuth2 客户端编号': (manager) => new OAuth2ClientRepository().selectByClientId(manager, clock, 'default'),
  字典类型名称: (manager) => new DictRepository().selectOneType(manager, clock, 'name', 'x'),
  字典类型: (manager) => new DictRepository().selectOneType(manager, clock, 'type', 'x'),
  字典数据值: (manager) => new DictRepository().selectOneData(manager, clock, { dict_type: 'x', value: '1' }),
  岗位名称: (manager) => new PostRepository().selectOneBy(manager, tenant, clock, 'name', 'x'),
  岗位编码: (manager) => new PostRepository().selectOneBy(manager, tenant, clock, 'code', 'x'),
  同级菜单名称: (manager) => new MenuRepository().selectOne(manager, clock, { parent_id: 0n, name: 'x' }),
  菜单组件名: (manager) => new MenuRepository().selectOne(manager, clock, { component_name: 'x' }),
  角色名称: (manager) => new RoleRepository().selectOne(manager, tenant, clock, 'name', 'x'),
  角色编码: (manager) => new RoleRepository().selectOne(manager, tenant, clock, 'code', 'x'),
  用户账号: (manager) => new AdminUserRepository().selectOne(manager, tenant, everyone, clock, 'username', 'x'),
  用户手机号: (manager) => new AdminUserRepository().selectOne(manager, tenant, everyone, clock, 'mobile', 'x'),
  用户邮箱: (manager) => new AdminUserRepository().selectOne(manager, tenant, everyone, clock, 'email', 'x'),
  社交客户端: (manager) => new SocialRepository().selectOneClient(manager, tenant, clock, 2, 20),
  社交用户的绑定: (manager) => new SocialRepository().selectOneBindUserId(manager, tenant, 2, 1n),
  同级部门名称: (manager) => new DeptRepository().selectByParentIdAndName(manager, tenant, everyone, clock, 0n, 'x'),
};

describe('仓储的 selectOne', () => {
  it.each(Object.entries(queries))('%s：没有行为 null，多于一行按系统异常', async (_name, query) => {
    await expect(query(database(0).manager)).resolves.toBeNull();
    await expect(query(database(2).manager)).rejects.toBeInstanceOf(SystemError);
  });
});

describe('SocialUserMapper#selectByTypeAndOpenid 是 selectFirstOne', () => {
  it('同一平台、openid 有两行时取编号最小的一行，不报错', async () => {
    const select = (count: number) => new SocialRepository().selectUserByTypeAndOpenid(database(count).manager, tenant, clock, 20, 'x');
    await expect(select(0)).resolves.toBeNull();
    await expect(select(2)).resolves.toMatchObject({ id: 1n });
  });
});

describe('已有重复行时的业务结果', () => {
  it('登录、刷新签发令牌：同一客户端编号有两行时系统异常，不取第一行签发', async () => {
    const service = (count: number) => new OAuth2ClientService(database(count).dataSource, new OAuth2ClientRepository(), clock);
    await expect(service(2).validOAuthClient('default')).rejects.toBeInstanceOf(SystemError);
    await expect(service(0).validOAuthClient('default')).rejects.toMatchObject({ code: 1_002_020_000 });
    await expect(service(1).validOAuthClient('default')).resolves.toMatchObject({ status: 0 });
  });

  it('管理端新增：已有一行报已存在，已有两行按系统异常，都不写入', async () => {
    const client = (count: number) =>
      new OAuth2ClientService(database(count).dataSource, new OAuth2ClientRepository(), clock).createOAuth2Client(1n, {
        clientId: 'default',
      } as OAuth2ClientSaveReqVO);
    const template = (count: number) =>
      new NotifyTemplateService(database(count).dataSource, new NotifyTemplateRepository(), clock).createNotifyTemplate(1n, {
        code: 'x',
      } as NotifyTemplateSaveReqVO);
    for (const create of [client, template]) {
      await expect(create(1)).rejects.toBeInstanceOf(ServiceException);
      await expect(create(2)).rejects.toBeInstanceOf(SystemError);
    }
  });
});
