import { describe, expect, it } from 'vitest';

import { auditColumns, insertedId, nonNullIds, parseLongSet, parseNullableLongSet, putRequestedId, updateAudit } from './columns.js';

describe('Set<Long> JSON 列', () => {
  it('NULL、空白为 null，[] 为空集合，去重保持首次出现顺序', () => {
    expect(parseLongSet(null)).toBeNull();
    expect(parseLongSet('  ')).toBeNull();
    expect(parseLongSet('[]')).toEqual([]);
    expect(parseLongSet('[3, "2", 3, 9223372036854775807]')).toEqual([3n, 2n, 9223372036854775807n]);
  });

  it('严格读取拒绝 null 成员；历史行读取保留 null 成员', () => {
    expect(() => parseLongSet('[null]')).toThrow(TypeError);
    expect(() => parseLongSet('[139,null]')).toThrow(TypeError);
    expect(parseNullableLongSet('[null]')).toEqual([null]);
    expect(parseNullableLongSet('[139, null, 139, null]')).toEqual([139n, null]);
    expect(() => parseNullableLongSet('[1,"x"]')).toThrow(TypeError);
    expect(() => parseNullableLongSet('{"a":1}')).toThrow(TypeError);
  });

  it('nonNullIds 只保留有效编号', () => {
    expect(nonNullIds([null])).toEqual([]);
    expect(nonNullIds([139n, null, 2n])).toEqual([139n, 2n]);
    expect(nonNullIds(null)).toEqual([]);
  });
});

describe('创建时请求里的 id', () => {
  it('非 null、非 0 时写入；null 与 0 时不写。新编号取 insertRow 返回的实际主键（PostgreSQL 为序列值，请求的 id 不生效）', () => {
    const values: Record<string, unknown> = {};
    putRequestedId(values, 1341n);
    expect(values).toEqual({ id: 1341n });
    expect(insertedId(1341n, 1341n)).toBe(1341n);
    expect(insertedId(1341n, 99n)).toBe(99n);
    for (const requested of [null, 0n]) {
      const empty: Record<string, unknown> = {};
      putRequestedId(empty, requested);
      expect(empty).toEqual({});
      expect(insertedId(requested, 99n)).toBe(99n);
    }
  });
});

describe('逻辑删除的审计列', () => {
  // MyBatis-Plus 的填充字段（INSERT_UPDATE）在 SET 里不加非空判断：匿名时 updater 照写 NULL
  it('update_time 取应用时钟；updater 总是写，匿名时为 NULL', () => {
    expect(updateAudit('2026-12-07 01:00:00', 318n)).toEqual({ update_time: '2026-12-07 01:00:00', updater: '318' });
    expect(updateAudit('2026-12-07 01:00:00', null)).toEqual({ update_time: '2026-12-07 01:00:00', updater: null });
  });
  it('插入的 creator、updater 匿名时为 NULL（不落到列默认值空串）', () => {
    expect(auditColumns(null)).toEqual({ creator: null, updater: null });
    expect(auditColumns(7n)).toEqual({ creator: '7', updater: '7' });
  });
});
