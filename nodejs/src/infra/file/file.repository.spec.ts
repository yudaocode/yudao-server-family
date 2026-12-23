import { DataSource, type EntityManager } from 'typeorm';
import { describe, expect, it, vi } from 'vitest';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import { FileContentRepository } from './file.repository.js';

/** content 列读出的值；undefined 表示没有这一行。 */
function database(content: unknown): EntityManager {
  const dataSource = new DataSource({ type: 'mysql', entities: [] });
  const records = content === undefined ? [] : [{ content }];
  vi.spyOn(dataSource, 'createQueryRunner').mockReturnValue({
    query: () => Promise.resolve({ records }),
    release: () => Promise.resolve(),
  } as unknown as ReturnType<DataSource['createQueryRunner']>);
  return dataSource.manager;
}

describe('FileContentRepository#selectLatest', () => {
  const read = (content: unknown) => new FileContentRepository().selectLatest(database(content), 1n, 'a.bin');

  it('原样返回二进制内容，没有行时为 null', async () => {
    const bytes = Buffer.from([0xff, 0x00, 0x80]);
    expect(await read(bytes)).toEqual(bytes);
    expect(await read(undefined)).toBeNull();
  });

  it('驱动读出的不是二进制：系统异常，不按文本重新编码', async () => {
    await expect(read('\ufffd')).rejects.toBeInstanceOf(SystemError);
  });
});
