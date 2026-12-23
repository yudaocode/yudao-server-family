// 删除文件的先后与失败时的结果，对照 Java FileServiceImpl#deleteFile、#deleteFileList（9be291b8 第 347～378 行）。
// 存储器用真实的 LocalFileClient（临时目录）；DB 存储器由公共用例 test_file_content、test_infra_file 覆盖。
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';

import type { DataSource } from 'typeorm';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { ErrorCodes } from '../enums/error-code.js';
import { LocalFileClient } from './client/local-file-client.js';
import type { FileConfigService } from './file-config.service.js';
import type { FileRepository, FileRow } from './file.repository.js';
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
