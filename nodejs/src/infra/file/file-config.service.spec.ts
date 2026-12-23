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

function setup() {
  const rows = new Map<bigint, FileConfigRow>();
  const repository = {
    selectById: (_manager: unknown, _clock: unknown, id: bigint) => Promise.resolve(rows.get(id) ?? null),
    selectMasters: () => Promise.resolve([...rows.values()].filter((row) => row.master)),
  };
  const service = new FileConfigService(
    { manager: {} } as DataSource,
    repository as unknown as FileConfigRepository,
    {} as FileContentRepository,
    new ZoneClock('Asia/Shanghai'),
  );
  const save = (values: Partial<FileConfigRow> = {}) =>
    rows.set(ID, { id: ID, name: '本地', storage: FileStorage.LOCAL, remark: null, master: false, config: local('http://a'), createTime: new Date(0), ...values });
  return { service, rows, save };
}

const local = (domain: string): string => JSON.stringify({ '@class': `${CLIENT}.local.LocalFileClientConfig`, basePath: base, domain });
const upload = async (service: FileConfigService, name: string): Promise<string> =>
  (await service.getFileClient(ID)).upload(Buffer.from('content'), name, 'text/plain', null);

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
});
