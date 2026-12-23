// 配置删除、改存储器之后客户端的去留，对照 Java FileConfigServiceImpl#clientCache 与 FileClientFactoryImpl（9be291b8）。
// 配置表是内存替身，存储器用真实的 LocalFileClient（临时目录）。
import { existsSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import type { DataSource } from 'typeorm';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { FileStorage } from '../enums/index.js';
import { FileConfigService } from './file-config.service.js';
import type { FileConfigRepository, FileConfigRow, FileContentRepository } from './file.repository.js';

const CLIENT = 'cn.iocoder.yudao.module.infra.framework.file.core.client';
const ID = 7n;

let base: string;
beforeEach(() => {
  base = mkdtempSync(join(tmpdir(), 'yudao-node-file-config-'));
});
afterEach(() => {
  rmSync(base, { recursive: true, force: true });
});

function setup(contents: Partial<FileContentRepository> = {}) {
  const rows = new Map<bigint, FileConfigRow>();
  const repository = {
    selectById: (_manager: unknown, _clock: unknown, id: bigint) => Promise.resolve(rows.get(id) ?? null),
    selectMasters: () => Promise.resolve([...rows.values()].filter((row) => row.master)),
  };
  const service = new FileConfigService(
    { manager: {} } as DataSource,
    repository as unknown as FileConfigRepository,
    contents as FileContentRepository,
    new ZoneClock('Asia/Shanghai'),
  );
  const save = (values: Partial<FileConfigRow> = {}) =>
    rows.set(ID, { id: ID, name: '本地', storage: FileStorage.LOCAL, remark: null, master: false, config: local('http://a'), createTime: new Date(0), ...values });
  return { service, rows, save };
}

const local = (domain: string): string => JSON.stringify({ '@class': `${CLIENT}.local.LocalFileClientConfig`, basePath: base, domain });
const db = (domain: string): string => JSON.stringify({ '@class': `${CLIENT}.db.DBFileClientConfig`, domain });
const upload = async (service: FileConfigService, name: string): Promise<string> =>
  (await service.getFileClient(ID)).upload(Buffer.from('content'), name, 'text/plain', null);

describe('切换与删除配置', () => {
  /** 记下写库的动作。commit 是第一次读出之后才提交的并发事务，之后再读就是它改过的行。 */
  function stored(row: Partial<FileConfigRow>, commit: (rows: FileConfigRow[]) => FileConfigRow[] = (rows) => rows) {
    let rows: FileConfigRow[] = [
      { id: 1n, name: '主', storage: FileStorage.DB, remark: null, master: true, config: db('http://a'), createTime: new Date(0) },
      { id: ID, name: '本地', storage: FileStorage.LOCAL, remark: null, master: false, config: local('http://a'), createTime: new Date(0), ...row },
    ];
    const writes: string[] = [];
    const write = (name: string) => () => Promise.resolve(void writes.push(name));
    const find = (ids: readonly bigint[]) => {
      const found = rows.filter((item) => ids.includes(item.id));
      rows = commit(rows);
      return found;
    };
    const service = new FileConfigService(
      { manager: {}, transaction: (...args: unknown[]) => (args.at(-1) as (manager: unknown) => Promise<unknown>)({}) } as unknown as DataSource,
      {
        selectById: (_manager: unknown, _clock: unknown, id: bigint) => Promise.resolve(find([id])[0] ?? null),
        selectByIds: (_manager: unknown, _clock: unknown, ids: readonly bigint[]) => Promise.resolve(find(ids)),
        update: write('update'),
        deleteByIds: write('delete'),
      } as unknown as FileConfigRepository,
      {} as FileContentRepository,
      new ZoneClock('Asia/Shanghai'),
    );
    return { service, writes };
  }
  const actions = {
    切换主配置: (service: FileConfigService) => service.updateFileConfigMaster(1n, ID),
    单个删除: (service: FileConfigService) => service.deleteFileConfig(1n, ID),
    批量删除: (service: FileConfigService) => service.deleteFileConfigList(1n, [ID], false),
  };

  it.each(Object.entries(actions))('%s：目标的 config 无法解析时按系统异常，不写库，先于主配置的判断', async (_name, act) => {
    for (const row of [{ config: '{' }, { config: '{"domain":"http://a"}' }, { config: '{', master: true }]) {
      const { service, writes } = stored(row);
      await expect(act(service)).rejects.toBeInstanceOf(SystemError);
      expect(writes).toEqual([]);
    }
  });

  it('目标不存在、是主配置时拒绝，不写库；批量删除忽略不存在的编号', async () => {
    const { service, writes } = stored({});
    await expect(service.updateFileConfigMaster(1n, 9n)).rejects.toMatchObject({ code: 1_001_006_000 });
    await expect(service.deleteFileConfig(1n, 9n)).rejects.toMatchObject({ code: 1_001_006_000 });
    await expect(service.deleteFileConfig(1n, 1n)).rejects.toMatchObject({ code: 1_001_006_001 });
    await expect(service.deleteFileConfigList(1n, [ID, 1n], false)).rejects.toMatchObject({ code: 1_001_006_001 });
    expect(writes).toEqual([]);
    await service.deleteFileConfigList(1n, [ID, 9n], false);
    expect(writes).toEqual(['delete']);
  });

  // 固定 Java 真实 HTTP：校验之后别的事务才提交，三个接口都返回成功，不复查
  it.each([
    ['切换主配置', '被删除', (rows: FileConfigRow[]) => rows.filter((row) => row.id !== ID), ['update', 'update']],
    ['单个删除', '变成主配置', (rows: FileConfigRow[]) => rows.map((row) => ({ ...row, master: row.id === ID })), ['delete']],
    ['批量删除', '变成主配置', (rows: FileConfigRow[]) => rows.map((row) => ({ ...row, master: row.id === ID })), ['delete']],
  ] as const)('%s：校验之后目标%s，照样成功', async (name, _change, commit, want) => {
    const { service, writes } = stored({}, commit);
    await actions[name](service);
    expect(writes).toEqual(want);
  });

  it.each(Object.entries(actions))('%s：config 为空白时不解析，照常执行', async (_name, act) => {
    const { service, writes } = stored({ config: ' ' });
    await act(service);
    expect(writes.length).toBeGreaterThan(0);
  });
});

describe('文件客户端', () => {
  it('删除用过的配置后，它的文件仍能读取、删除；作为主配置用过的也一样', async () => {
    for (const master of [false, true]) {
      const { service, rows, save } = setup();
      save({ master });
      const client = master ? await service.getMasterFileClient() : await service.getFileClient(ID);
      await client.upload(Buffer.from('content'), 'a.txt', 'text/plain', null);
      rows.clear();
      const left = await service.getFileClient(ID);
      expect((await left.read('a.txt'))?.toString()).toBe('content');
      await left.delete('a.txt');
      expect(existsSync(join(base, 'a.txt'))).toBe(false);
      // 主配置只从库里取，不回退到用过的客户端
      await expect(service.getMasterFileClient()).rejects.toBeInstanceOf(SystemError);
    }
  });

  it('删除从未用过的配置后取客户端按系统异常', async () => {
    const { service, rows, save } = setup();
    save();
    expect((await service.getFileConfig(ID))?.row.id).toBe(ID);
    rows.clear();
    await expect(service.getFileClient(ID)).rejects.toBeInstanceOf(SystemError);
  });

  it('修改配置后立即按新配置工作；删除后沿用最近一次用过的配置', async () => {
    const { service, rows, save } = setup();
    save();
    expect(await upload(service, 'a.txt')).toBe('http://a/admin-api/infra/file/7/get/a.txt');
    save({ config: local('http://b') });
    expect(await upload(service, 'a.txt')).toBe('http://b/admin-api/infra/file/7/get/a.txt');
    save({ config: local('http://c') });
    rows.clear();
    expect(await upload(service, 'a.txt')).toBe('http://b/admin-api/infra/file/7/get/a.txt');
  });

  it('只改存储器、配置类型没变：用过的客户端照常工作，没用过的按系统异常', async () => {
    const used = setup();
    used.save();
    await upload(used.service, 'a.txt');
    used.save({ storage: FileStorage.DB });
    expect(await upload(used.service, 'b.txt')).toBe('http://a/admin-api/infra/file/7/get/b.txt');
    expect(existsSync(join(base, 'b.txt'))).toBe(true);

    const fresh = setup();
    fresh.save({ storage: FileStorage.DB });
    await expect(fresh.service.getFileClient(ID)).rejects.toBeInstanceOf(SystemError);
  });

  it('用过的客户端换成另一种配置类型后按系统异常，删除配置也不恢复', async () => {
    const { service, rows, save } = setup();
    save();
    await upload(service, 'a.txt');
    save({ storage: FileStorage.DB, config: JSON.stringify({ '@class': `${CLIENT}.db.DBFileClientConfig`, domain: 'http://a' }) });
    await expect(service.getFileClient(ID)).rejects.toBeInstanceOf(SystemError);
    rows.clear();
    await expect(service.getFileClient(ID)).rejects.toBeInstanceOf(SystemError);
  });

  it('用过的数据库客户端换成另一种配置类型：仍能读取、删除；上传写入内容后才在拼地址时出错', async () => {
    const stored = new Map<string, Buffer>();
    const contents = {
      insert: (_manager: unknown, values: Record<string, unknown>) => {
        stored.set(values.path as string, values.content as Buffer);
        return Promise.resolve(1n);
      },
      selectLatest: (_manager: unknown, _configId: bigint, path: string) => Promise.resolve(stored.get(path) ?? null),
      deleteByConfigIdAndPath: (_manager: unknown, _configId: bigint, path: string) => Promise.resolve(stored.delete(path) ? 1 : 0),
    };
    const { service, rows, save } = setup(contents);
    save({ storage: FileStorage.DB, config: db('http://a') });
    await upload(service, 'a.txt');
    save({ storage: FileStorage.LOCAL, config: local('http://b') });
    for (const deleted of [false, true]) {
      if (deleted) {
        rows.clear();
      }
      const client = await service.getFileClient(ID);
      expect((await client.read('a.txt'))?.toString()).toBe('content');
      await expect(client.upload(Buffer.from('new'), 'b.txt', 'text/plain', null)).rejects.toBeInstanceOf(SystemError);
      expect(stored.get('b.txt')?.toString()).toBe('new');
      await client.delete('b.txt');
      expect([...stored.keys()]).toEqual(['a.txt']);
    }

    const fresh = setup(contents);
    fresh.save({ storage: FileStorage.DB, config: local('http://b') });
    await expect(fresh.service.getFileClient(ID)).rejects.toBeInstanceOf(SystemError);
  });
});
