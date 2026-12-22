import { describe, expect, it, vi } from 'vitest';
import type { EntityManager } from 'typeorm';

import { cleanBefore } from './clean.js';
import { findInSet, qualifiedColumn, quoteIdentifier, selectColumnsAs } from './dialect.js';
import { jsonContainsIfPresent, localDateLikeIfPresent, localDateTimeLikeIfPresent, localDateTimeLikeText, lockRows } from './where.js';
import { ZoneClock } from './zone-clock.js';

function fakeManager(type: string, results: unknown[] = []) {
  const calls: { sql: string; parameters: unknown[] | undefined }[] = [];
  const manager = {
    connection: { options: { type } },
    query: async (sql: string, parameters?: unknown[]) => {
      calls.push({ sql, parameters });
      return results[calls.length - 1];
    },
  } as unknown as EntityManager;
  return { manager, calls };
}

describe('SQL Server 的方言片段', () => {
  const { manager } = fakeManager('mssql');

  it('findInSet 为 DbTypeEnum.SQL_SERVER 的 CHARINDEX 模板，标识符用双引号', () => {
    expect(findInSet(manager, 'website', 't.websites')).toBe("CHARINDEX(',' + CAST(:website AS NVARCHAR(255)) + ',', ',' + t.websites + ',') > 0");
    expect(qualifiedColumn(manager, 't', 'or"der')).toBe('t."or""der"');
  });

  it('清理按 TOP 的子查询选一批，行数取 [rows, rowCount]', async () => {
    const { manager: cleaning, calls } = fakeManager('mssql', [[[], 2], [[], 1]]);
    expect(await cleanBefore(cleaning, new ZoneClock('Asia/Shanghai'), 'infra_job_log', 'create_time', 14, 2)).toBe(3);
    expect(calls[0]?.sql).toBe('DELETE FROM infra_job_log WHERE id IN (SELECT TOP (@1) id FROM infra_job_log WHERE create_time < @0)');
    expect(calls).toHaveLength(2);
  });
});

describe('lockRows', () => {
  it.each([
    ['mysql', 'pessimistic_read'],
    ['postgres', 'pessimistic_read'],
    ['mssql', 'pessimistic_write'],
  ])('%s 的共享锁为 %s，排他锁都是 pessimistic_write', (type, share) => {
    const setLock = vi.fn();
    const query = { connection: { options: { type } }, setLock } as never;
    lockRows(query, 'share');
    lockRows(query, 'update');
    expect(setLock.mock.calls).toEqual([[share], ['pessimistic_write']]);
  });
});

describe('findInSet（MyBatisUtils#findInSet 的方言片段）', () => {
  it('MySQL 为 FIND_IN_SET，PostgreSQL 为 DbTypeEnum.POSTGRE_SQL 的 POSITION 模板', () => {
    expect(findInSet(fakeManager('mysql').manager, 'website', 't.websites')).toBe('FIND_IN_SET(:website, t.websites) <> 0');
    expect(findInSet(fakeManager('postgres').manager, 'website', 't.websites')).toBe(
      "POSITION(',' || CAST(:website AS VARCHAR) || ',' IN ',' || t.websites || ',') > 0",
    );
  });
});

describe('quoteIdentifier、qualifiedColumn、selectColumnsAs（代码生成物的列名）', () => {
  it('MySQL 反引号、PostgreSQL 双引号，名字里的同种引号写两次', () => {
    const mysql = fakeManager('mysql').manager;
    const postgres = fakeManager('postgres').manager;
    expect(quoteIdentifier(mysql, 'a`b"c')).toBe('`a``b"c`');
    expect(quoteIdentifier(postgres, 'a`b"c')).toBe('"a`b""c"');
    expect(qualifiedColumn(mysql, 't', 'order')).toBe('t.`order`');
    expect(qualifiedColumn(postgres, 't', 'Order')).toBe('t."Order"');
    expect(selectColumnsAs(mysql, 't', ['id', 'ship_date'])).toEqual(['t.`id` AS `id`', 't.`ship_date` AS `ship_date`']);
    expect(selectColumnsAs(postgres, 't', ['id', 'ship_date'])).toEqual(['t."id" AS "id"', 't."ship_date" AS "ship_date"']);
  });
});

describe('cleanBefore（SqlDialectUtils#deleteBatchByLessThan）', () => {
  it('MySQL 按 DELETE … LIMIT 分批，affectedRows 不足一批时结束', async () => {
    const { manager, calls } = fakeManager('mysql', [{ affectedRows: 2 }, { affectedRows: 1 }]);
    expect(await cleanBefore(manager, new ZoneClock('Asia/Shanghai'), 'infra_job_log', 'create_time', 14, 2)).toBe(3);
    expect(calls.map((call) => call.sql)).toEqual([
      'DELETE FROM infra_job_log WHERE create_time < ? LIMIT ?',
      'DELETE FROM infra_job_log WHERE create_time < ? LIMIT ?',
    ]);
    expect(calls[0]?.parameters?.[1]).toBe(2);
  });

  it('PostgreSQL 的 DELETE 不支持 LIMIT：按主键 id 的子查询选一批，行数取原生结果的 [rows, rowCount]', async () => {
    const { manager, calls } = fakeManager('postgres', [[[], 2], [[], 0]]);
    expect(await cleanBefore(manager, new ZoneClock('Asia/Shanghai'), 'infra_job_log', 'create_time', 14, 2)).toBe(2);
    expect(calls[0]?.sql).toBe('DELETE FROM infra_job_log WHERE id IN (SELECT id FROM infra_job_log WHERE create_time < $1 LIMIT $2)');
    expect(calls).toHaveLength(2);
  });
});

describe('jsonContainsIfPresent（代码生成物的多选条件）', () => {
  function query(type: string) {
    const wheres: Array<[string, Record<string, unknown>]> = [];
    const q = {
      connection: { options: { type } },
      andWhere: (sql: string, params: Record<string, unknown>) => {
        wheres.push([sql, params]);
        return q;
      },
    };
    return { q: q as never, wheres };
  }

  it('MySQL 为 JSON_CONTAINS(列, JSON_ARRAY(值))，数值先转整数', () => {
    const { q, wheres } = query('mysql');
    jsonContainsIfPresent(q, 't.ids', 5n, false);
    jsonContainsIfPresent(q, 't.tags', 'a', true);
    expect(wheres.map(([sql]) => sql.replace(/:p\w+/g, ':p'))).toEqual([
      'JSON_CONTAINS(t.ids, JSON_ARRAY(CAST(:p AS SIGNED)))',
      'NOT JSON_CONTAINS(t.tags, JSON_ARRAY(:p))',
    ]);
  });

  it('PostgreSQL 为 jsonb 的 @>：数值同 SqlDialectUtils#jsonArrayContains，文本、布尔用 jsonb_build_array；null 与空串不加条件', () => {
    const { q, wheres } = query('postgres');
    jsonContainsIfPresent(q, 't.ids', 5n, false);
    jsonContainsIfPresent(q, 't.tags', 'a', true);
    jsonContainsIfPresent(q, 't.flags', true, false);
    jsonContainsIfPresent(q, 't.tags', null, false);
    jsonContainsIfPresent(q, 't.tags', '', false);
    expect(wheres.map(([sql]) => sql.replace(/:p\w+/g, ':p'))).toEqual([
      "(CAST(t.ids AS jsonb) @> CAST(CONCAT('[', CAST(CAST(:p AS BIGINT) AS TEXT), ']') AS jsonb))",
      'NOT (CAST(t.tags AS jsonb) @> jsonb_build_array(CAST(:p AS TEXT)))',
      '(CAST(t.flags AS jsonb) @> jsonb_build_array(CAST(:p AS BOOLEAN)))',
    ]);
    expect(Object.values(wheres[0]?.[1] ?? {})).toEqual(['5']);
  });

  it('SQL Server 用 OPENJSON 展开，按成员类型与文本比较；列为 NULL 时取反也不命中', () => {
    const { q, wheres } = query('mssql');
    jsonContainsIfPresent(q, 't.ids', 5n, false);
    jsonContainsIfPresent(q, 't.tags', 'a', true);
    jsonContainsIfPresent(q, 't.flags', true, false);
    expect(wheres.map(([sql]) => sql.replace(/:p\w+/g, ':p'))).toEqual([
      '(t.ids IS NOT NULL AND EXISTS (SELECT 1 FROM OPENJSON(t.ids) j WHERE j.[type] = 2 AND j.[value] = :p))',
      '(t.tags IS NOT NULL AND NOT EXISTS (SELECT 1 FROM OPENJSON(t.tags) j WHERE j.[type] = 1 AND j.[value] = :p))',
      '(t.flags IS NOT NULL AND EXISTS (SELECT 1 FROM OPENJSON(t.flags) j WHERE j.[type] = 3 AND j.[value] = :p))',
    ]);
    expect(wheres.map(([, params]) => Object.values(params)[0])).toEqual(['5', 'a', 'true']);
  });
});

describe('代码生成物日期列的 LIKE（Node 自定，Java 生成的 Mapper 编译不过）', () => {
  function query(type: string) {
    const wheres: Array<[string, Record<string, unknown>]> = [];
    const q = {
      connection: { options: { type } },
      andWhere: (sql: string, params: Record<string, unknown>) => {
        wheres.push([sql, params]);
        return q;
      },
    };
    return { q: q as never, wheres };
  }

  it('列按方言显式格式化成文本：MySQL DATE_FORMAT，PostgreSQL to_char（到微秒）；null 与空串不加条件', () => {
    for (const [type, date, dateTime] of [
      ['mysql', "DATE_FORMAT(t.d, '%Y-%m-%d') LIKE :p", "DATE_FORMAT(t.dt, '%Y-%m-%d %H:%i:%s.%f') LIKE :p"],
      ['postgres', "to_char(t.d, 'YYYY-MM-DD') LIKE :p", "to_char(t.dt, 'YYYY-MM-DD HH24:MI:SS.US') LIKE :p"],
      ['mssql', 'CONVERT(VARCHAR(10), t.d, 23) LIKE :p', 'CONVERT(VARCHAR(26), CAST(t.dt AS DATETIME2(6)), 121) LIKE :p'],
    ] as const) {
      const { q, wheres } = query(type);
      localDateLikeIfPresent(q, 't.d', '2000-01-02');
      localDateTimeLikeIfPresent(q, 't.dt', '2000-01-02 12:00:00.500');
      localDateLikeIfPresent(q, 't.d', null);
      localDateTimeLikeIfPresent(q, 't.dt', '');
      expect(wheres.map(([sql]) => sql.replace(/:p\w+/g, ':p'))).toEqual([date, dateTime]);
      expect(wheres.map(([, params]) => Object.values(params)[0])).toEqual(['%2000-01-02%', '%2000-01-02 12:00:00.5%']);
    }
  });

  it('LocalDateTime 的值去掉小数末尾的 0，全为 0 时连小数点去掉', () => {
    expect(localDateTimeLikeText('2000-01-02 12:00:00')).toBe('2000-01-02 12:00:00');
    expect(localDateTimeLikeText('2000-01-02 12:00:00.000')).toBe('2000-01-02 12:00:00');
    expect(localDateTimeLikeText('2000-01-02 12:00:00.')).toBe('2000-01-02 12:00:00');
    expect(localDateTimeLikeText('2000-01-02 12:00:00.120')).toBe('2000-01-02 12:00:00.12');
    expect(localDateTimeLikeText('2000-01-02 12:00:00.123456789')).toBe('2000-01-02 12:00:00.123456789');
  });
});
