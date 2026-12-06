import { describe, expect, it } from 'vitest';

import { ZoneClock } from './zone-clock.js';

describe('ZoneClock', () => {
  const shanghai = new ZoneClock('Asia/Shanghai');

  it('按配置的时区读写本地时间，毫秒往返', () => {
    const date = new Date(Date.UTC(2026, 11, 6, 1, 2, 3, 456));
    expect(shanghai.format(date)).toBe('2026-12-06 09:02:03.456');
    expect(shanghai.parse('2026-12-06 09:02:03.456').getTime()).toBe(date.getTime());
    expect(shanghai.parse('2026-12-06 09:02:03').getTime()).toBe(date.getTime() - 456);
  });

  it('夏令时时区：重叠取较早时刻，缺口向后顺延', () => {
    const newYork = new ZoneClock('America/New_York');
    // 2026-11-01 01:30 在纽约出现两次（EDT、EST），java.time 默认取较早的 EDT（UTC-4）
    expect(newYork.parse('2026-11-01 01:30:00').toISOString()).toBe('2026-11-01T05:30:00.000Z');
    // 2026-03-08 02:30 不存在，ZonedDateTime#ofLocal 顺延到 03:30 EDT
    expect(newYork.parse('2026-03-08 02:30:00').toISOString()).toBe('2026-03-08T07:30:00.000Z');
    expect(newYork.parse('2026-07-01 12:00:00').toISOString()).toBe('2026-07-01T16:00:00.000Z');
  });

  it('格式不对时报错', () => {
    expect(() => shanghai.parse('2026/12/06')).toThrow('无法解析的时间');
  });

  it('校验时区名', () => {
    expect(ZoneClock.isValidZone('Asia/Shanghai')).toBe(true);
    expect(ZoneClock.isValidZone('Mars/Base')).toBe(false);
  });
});
