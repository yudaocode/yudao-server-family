// 上传、删除文件的先后与失败时的结果，对照 Java FileServiceImpl#createFile、#deleteFile、#deleteFileList（9be291b8）。
// LOCAL 存储器用真实的 LocalFileClient（临时目录），DB 存储器的内容表是内存替身；真库由公共用例 test_file_content、
// test_infra_file 覆盖。
import { existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';

import type { DataSource, EntityManager } from 'typeorm';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { ErrorCodes } from '../enums/error-code.js';
import { DbFileClient } from './client/db-file-client.js';
import type { FileClient } from './client/file-client.js';
import { LocalFileClient } from './client/local-file-client.js';
import type { FileConfigService } from './file-config.service.js';
import type { FileContentRepository, FileRepository, FileRow } from './file.repository.js';
import { FileService } from './file.service.js';

const CONFIG = 7n;

let base: string;
beforeEach(() => {
  base = mkdtempSync(join(tmpdir(), 'yudao-node-file-delete-'));
});
afterEach(() => {
  rmSync(base, { recursive: true, force: true });
});

/** 写好内容并返回记录；path 不合法时只有记录。 */
function file(id: bigint, path: string, configId: bigint | null = CONFIG): FileRow {
  if (!path.startsWith('..')) {
    mkdirSync(dirname(join(base, path)), { recursive: true });
    writeFileSync(join(base, path), 'content');
  }
  return { id, configId, name: 'a.txt', path, url: '', type: 'text/plain', size: 7n, createTime: new Date(0) };
}

function setup(rows: readonly FileRow[]) {
  const deleted: Array<{ ids: readonly bigint[]; updater: unknown; contentLeft: string[] }> = [];
  const repository = {
    selectById: (_manager: unknown, _clock: unknown, id: bigint) => Promise.resolve(rows.find((row) => row.id === id) ?? null),
    selectByIds: (_manager: unknown, _clock: unknown, ids: readonly bigint[]) => Promise.resolve(rows.filter((row) => ids.includes(row.id))),
    deleteByIds: (_manager: unknown, ids: readonly bigint[], audit: Record<string, string | null>) => {
      // 删记录时内容应当已经全部删除
      deleted.push({ ids, updater: audit.updater, contentLeft: rows.filter((row) => has(row)).map((row) => row.path) });
      return Promise.resolve(ids.length);
    },
  };
  const configs = {
    getFileClient: (id: bigint) =>
      id === CONFIG ? Promise.resolve(new LocalFileClient(CONFIG, base, 'http://h')) : Promise.reject(new SystemError(`文件配置 ${id} 不存在`)),
  };
  const service = new FileService(
    { manager: {} } as DataSource,
    repository as unknown as FileRepository,
    configs as unknown as FileConfigService,
    new ZoneClock('Asia/Shanghai'),
  );
  return { service, deleted };
}

const has = (row: FileRow): boolean => existsSync(join(base, row.path));

describe('删除文件', () => {
  it('批量删除：内容全部删除后才删记录，不存在的编号照样传给删除语句', async () => {
    const rows = [file(1n, 'd/a.txt'), file(2n, 'd/b.txt')];
    const { service, deleted } = setup(rows);
    await service.deleteFileList(9n, [1n, 2n, 999n], false);
    expect(deleted).toEqual([{ ids: [1n, 2n, 999n], updater: '9', contentLeft: [] }]);
  });

  it('批量删除中途失败：前面的内容已删，后面的不处理，记录全部保留', async () => {
    const cases: Array<[FileRow, unknown]> = [
      [file(2n, '../b.txt'), { code: ErrorCodes.FILE_PATH_INVALID.code }],
      [file(2n, 'd/no-config.txt', null), new SystemError('文件记录没有配置编号')],
      [file(2n, 'd/gone-config.txt', 8n), new SystemError('文件配置 8 不存在')],
    ];
    for (const [bad, error] of cases) {
      const rows = [file(1n, 'd/a.txt'), bad, file(3n, 'd/c.txt')] as const;
      const { service, deleted } = setup(rows);
      const result = expect(service.deleteFileList(9n, [1n, 2n, 3n], false), bad.path).rejects;
      await (error instanceof Error ? result.toThrow(error.message) : result.toMatchObject(error as object));
      expect([has(rows[0]), has(rows[2])], bad.path).toEqual([false, true]);
      expect(deleted, bad.path).toEqual([]);
    }
  });

  it('批量删除空集合按系统异常，不删任何东西', async () => {
    const { service, deleted } = setup([]);
    await expect(service.deleteFileList(9n, [], true)).rejects.toThrow(SystemError);
    expect(deleted).toEqual([]);
  });

  it('单个删除：先删内容再删记录；路径不合法或记录不存在时都不删', async () => {
    const rows = [file(1n, 'd/a.txt'), file(2n, '../b.txt')];
    const { service, deleted } = setup(rows);
    await expect(service.deleteFile(9n, 2n)).rejects.toMatchObject({ code: ErrorCodes.FILE_PATH_INVALID.code });
    await expect(service.deleteFile(9n, 3n)).rejects.toMatchObject({ code: ErrorCodes.FILE_NOT_EXISTS.code });
    expect(deleted).toEqual([]);
    expect(has(rows[0]!)).toBe(true);
    await service.deleteFile(9n, 1n);
    expect(deleted).toEqual([{ ids: [1n], updater: '9', contentLeft: [] }]);
  });
});

/** 上传与登记都落在内存里；事务回滚时内容表恢复原样，用来区分内容是否与记录同一事务。 */
function setupUpload(storage: 'db' | 'local', failure: Error | null = null) {
  const steps: string[] = [];
  const records: Array<Record<string, unknown>> = [];
  let contents: Array<Record<string, unknown>> = [];
  const manager = {} as EntityManager;
  const dataSource = {
    manager,
    transaction: async (work: (manager: EntityManager) => Promise<unknown>) => {
      const before = [...contents];
      try {
        return await work({} as EntityManager);
      } catch (error) {
        contents = before;
        throw error;
      }
    },
  };
  const clock = new ZoneClock('Asia/Shanghai');
  const contentRepository = {
    insert: (_manager: unknown, values: Record<string, unknown>) => {
      steps.push('content');
      contents.push(values);
      return Promise.resolve(1n);
    },
  };
  const repository = {
    insert: (_manager: unknown, values: Record<string, unknown>) => {
      steps.push('record');
      if (failure !== null) {
        return Promise.reject(failure);
      }
      records.push(values);
      return Promise.resolve(1n);
    },
  };
  const client: FileClient =
    storage === 'db'
      ? new DbFileClient(CONFIG, 'http://h', manager, contentRepository as unknown as FileContentRepository, clock)
      : new LocalFileClient(CONFIG, base, 'http://h');
  const service = new FileService(
    dataSource as unknown as DataSource,
    repository as unknown as FileRepository,
    { getMasterFileClient: () => Promise.resolve(client) } as unknown as FileConfigService,
    clock,
  );
  return { service, steps, records, contents: () => contents };
}

describe('上传文件', () => {
  const upload = { name: 'a.txt', content: Buffer.from('hello') };

  it('DB 存储器：先写内容再登记记录', async () => {
    const { service, steps, records, contents } = setupUpload('db');
    const url = await service.createFile(9n, upload, '');
    expect(steps).toEqual(['content', 'record']);
    expect(contents()).toMatchObject([{ config_id: CONFIG, content: upload.content, creator: '9' }]);
    const path = contents()[0]!.path as string;
    expect(path).toMatch(/^\d{8}\/a\.txt$/);
    expect(url).toBe(`http://h/admin-api/infra/file/7/get/${path}`);
    expect(records).toMatchObject([{ config_id: CONFIG, name: 'a.txt', path, url, type: 'text/plain', size: 5n, creator: '9' }]);
  });

  it('登记失败时报原错误，内容保留：DB 存储器的内容行、LOCAL 的文件', async () => {
    const db = setupUpload('db', new Error('登记失败'));
    await expect(db.service.createFile(9n, upload, '')).rejects.toThrow('登记失败');
    expect(db.contents()).toHaveLength(1);

    const local = setupUpload('local', new Error('登记失败'));
    await expect(local.service.createFile(9n, upload, '')).rejects.toThrow('登记失败');
    expect(readdirSync(base, { recursive: true }).filter((name) => /^\d{8}\/a\.txt$/.test(String(name)))).toHaveLength(1);
  });
});

describe('删除文件时存储器报错', () => {
  it('批量删除：前面的内容已删，报错的与后面的保留，记录不删', async () => {
    const outside = mkdtempSync(join(tmpdir(), 'yudao-node-file-outside-'));
    try {
      symlinkSync(outside, join(base, 'link'));
      const rows = [file(1n, 'd/a.txt'), file(2n, 'link/b.txt'), file(3n, 'd/c.txt')];
      const { service, deleted } = setup(rows);
      // 经符号链接越出存储目录，LocalFileClient 拒绝删除
      await expect(service.deleteFileList(9n, [1n, 2n, 3n], false)).rejects.toThrow('越出');
      expect(rows.map(has)).toEqual([false, true, true]);
      expect(deleted).toEqual([]);
    } finally {
      rmSync(outside, { recursive: true, force: true });
    }
  });
});
