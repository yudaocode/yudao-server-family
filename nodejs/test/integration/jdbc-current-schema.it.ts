/**
 * 外置 `jdbc:postgresql://` 数据源的 currentSchema（infra/datasource/jdbc.ts searchPathOption）：在本轮 PostgreSQL 上建名字带空格、
 * 制表符的合法 schema（加引号的标识符），经 openJdbc 连接，断言 current_schema()、search_path 与代码生成读到的表。
 * MySQL 轮跳过。修订前只转义反斜杠与空格的写法，在同一台服务器上对制表符名的实际结果一并记录。
 */
import pg from 'pg';
import type { DataSource } from 'typeorm';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import type { RedisClient } from '../../src/framework/redis/redis.js';
import { MetaReader } from '../../src/infra/codegen/meta/meta.js';
import { openJdbc } from '../../src/infra/datasource/jdbc.js';
import { connect, disconnect, isPostgres, suffix } from './support.js';

const tag = suffix();
const spaced = `it 销售 ${tag}`;
const tabbed = `it\ttab ${tag}`;
const quote = (name: string) => `"${name.replace(/"/g, '""')}"`;

let resources: { dataSource: DataSource; redis: RedisClient };
let target: URL;

function jdbcUrl(currentSchema: string): string {
  return `jdbc:postgresql://${target.hostname}:${target.port}${target.pathname}?sslmode=disable&currentSchema=${encodeURIComponent(currentSchema)}`;
}

describe.skipIf(!isPostgres())('外置 PostgreSQL 数据源的 currentSchema 含空白', () => {
  beforeAll(async () => {
    resources = await connect();
    target = new URL(process.env.YUDAO_TEST_DATABASE_URL ?? '');
    for (const [index, name] of [spaced, tabbed].entries()) {
      await resources.dataSource.query(`CREATE SCHEMA ${quote(name)}`);
      await resources.dataSource.query(`CREATE TABLE ${quote(name)}.it_schema_probe_${index} (id bigint PRIMARY KEY)`);
    }
  });

  afterAll(async () => {
    for (const name of [spaced, tabbed]) {
      await resources.dataSource.query(`DROP SCHEMA IF EXISTS ${quote(name)} CASCADE`);
    }
    await disconnect(resources);
  });

  const user = () => decodeURIComponent(target.username);
  const password = () => decodeURIComponent(target.password);

  it.each([
    ['带空格的名字', quote(spaced), spaced, 'it_schema_probe_0'],
    ['逗号后带空格的列表', `${quote(spaced)}, public`, spaced, 'it_schema_probe_0'],
    ['带制表符的名字', quote(tabbed), tabbed, 'it_schema_probe_1'],
  ])('%s：search_path 原样生效，代码生成读到该 schema 的表', async (_label, currentSchema, expected, table) => {
    const connection = await openJdbc(jdbcUrl(currentSchema), user(), password());
    try {
      const [row] = await connection.query("SELECT current_schema() AS s, current_setting('search_path') AS p", []);
      expect(row?.s).toBe(expected);
      expect(row?.p).toBe(currentSchema);
      const tables = await new MetaReader((sql, params) => connection.query(sql, params), connection.dialect).allTables();
      expect(tables.map((item) => item.name)).toEqual([table]);
    } finally {
      await connection.close();
    }
  });

  it('修订前只转义反斜杠与空格：制表符把 options 拆开，search_path 只拿到前半截，服务端拒绝连接', async () => {
    const client = new pg.Client({
      host: target.hostname,
      port: Number(target.port),
      user: user(),
      password: password(),
      database: decodeURIComponent(target.pathname.slice(1)),
      options: `-c search_path=${quote(tabbed).replace(/[\\ ]/g, '\\$&')}`,
    });
    client.on('error', () => undefined);
    const error = await client.connect().then(
      () => null,
      (caught: unknown) => caught,
    );
    await client.end().catch(() => undefined);
    expect(error).toBeInstanceOf(Error);
    expect(String((error as Error).message)).toBe('invalid value for parameter "search_path": ""it"');
  });
});
