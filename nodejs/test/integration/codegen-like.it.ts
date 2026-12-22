/**
 * 代码生成物日期列 LIKE 的命中行（Node 自定的条件，见 framework/db/where.ts）。在本轮 MySQL 或 PostgreSQL 上建一张临时表，
 * DATE 与微秒精度的 datetime 列各一，经真实的 TypeORM QueryBuilder 跑 localDateLikeIfPresent、localDateTimeLikeIfPresent，
 * 断言实际命中的行。值是 QueryBinder 绑定之后的形状（yyyy-MM-dd；本地时间文本，小数原样）。
 *
 * 固定 Java 9be291b8 生成的 Mapper 编译不过，这里只有 Node 自己的数据库结果，不是与 Java 对照的结果。
 */
import type { DataSource, ObjectLiteral, SelectQueryBuilder } from 'typeorm';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import { localDateLikeIfPresent, localDateTimeLikeIfPresent } from '../../src/framework/db/where.js';
import type { RedisClient } from '../../src/framework/redis/redis.js';
import { connect, disconnect, dbName, isPostgres, isSqlServer, suffix } from './support.js';

let resources: { dataSource: DataSource; redis: RedisClient };
const table = `it_codegen_like_${suffix()}`;

beforeAll(async () => {
  resources = await connect();
  const { dataSource } = resources;
  if (isPostgres()) {
    await dataSource.query(`CREATE TABLE ${table} (id bigint PRIMARY KEY, ship_date date NULL, check_time timestamp(6) NULL)`);
  } else {
    const dateTime = isSqlServer() ? 'DATETIME2' : 'DATETIME(6)';
    await dataSource.query(`CREATE TABLE ${table} (id bigint PRIMARY KEY, ship_date DATE NULL, check_time ${dateTime} NULL)`);
  }
  await dataSource.query(
    `INSERT INTO ${table} (id, ship_date, check_time) VALUES ` +
      "(405, '2000-01-02', '2000-01-02 12:00:00'), (406, '2000-01-03', '2000-01-02 12:00:00.5'), " +
      "(407, '2000-01-12', '2000-01-12 08:30:00.25'), (408, NULL, NULL)",
  );
});

afterAll(async () => {
  await resources.dataSource.query(`DROP TABLE ${table}`);
  await disconnect(resources);
});

async function ids(where: (query: SelectQueryBuilder<ObjectLiteral>) => void): Promise<string[]> {
  const query = resources.dataSource.createQueryBuilder().select('t.id', 'id').from(table, 't').orderBy('t.id');
  where(query);
  const rows = (await query.getRawMany()) as Array<{ id: unknown }>;
  return rows.map((row) => String(row.id));
}

describe(`代码生成物日期列的 LIKE（真 ${dbName()}）`, () => {
  it('DATE：列格式化成 yyyy-MM-dd 后包含即命中，等同按天相等；null 与空串不加条件，NULL 行不命中', async () => {
    expect(await ids((q) => localDateLikeIfPresent(q, 't.ship_date', '2000-01-02'))).toEqual(['405']);
    expect(await ids((q) => localDateLikeIfPresent(q, 't.ship_date', '2000-01-12'))).toEqual(['407']);
    expect(await ids((q) => localDateLikeIfPresent(q, 't.ship_date', '1999-12-31'))).toEqual([]);
    expect(await ids((q) => localDateLikeIfPresent(q, 't.ship_date', null))).toEqual(['405', '406', '407', '408']);
    expect(await ids((q) => localDateLikeIfPresent(q, 't.ship_date', ''))).toEqual(['405', '406', '407', '408']);
  });

  it('LocalDateTime：列格式化到微秒后包含即命中；整秒命中该秒内的小数，小数按去掉末尾 0 的前缀命中，超出微秒的不命中', async () => {
    const like = (value: string | null) => ids((q) => localDateTimeLikeIfPresent(q, 't.check_time', value));
    expect(await like('2000-01-02 12:00:00')).toEqual(['405', '406']);
    expect(await like('2000-01-02 12:00:00.000')).toEqual(['405', '406']);
    expect(await like('2000-01-02 12:00:00.5')).toEqual(['406']);
    expect(await like('2000-01-02 12:00:00.500')).toEqual(['406']);
    expect(await like('2000-01-12 08:30:00.2')).toEqual(['407']);
    expect(await like('2000-01-12 08:30:00.25')).toEqual(['407']);
    expect(await like('2000-01-02 12:00:01')).toEqual([]);
    expect(await like('2000-01-02 12:00:00.0000001')).toEqual([]);
    expect(await like(null)).toEqual(['405', '406', '407', '408']);
    expect(await like('')).toEqual(['405', '406', '407', '408']);
  });

  it('两个条件同时生效', async () => {
    expect(
      await ids((q) => {
        localDateLikeIfPresent(q, 't.ship_date', '2000-01-03');
        localDateTimeLikeIfPresent(q, 't.check_time', '2000-01-02 12:00:00');
      }),
    ).toEqual(['406']);
  });
});
