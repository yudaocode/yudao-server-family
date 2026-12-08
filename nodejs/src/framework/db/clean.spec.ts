import { describe, expect, it } from 'vitest';

import { cleanCutoff } from './clean.js';
import { ZoneClock } from './zone-clock.js';

describe('cleanCutoff', () => {
  // 期望来自 output/family-six-system-infra.PUzvG2/go/r7/cutoff-probe/CutoffProbe.java 在 JDK 17.0.17 上的实跑
  // （同 Go TestCleanCutoffMatchesJava）：`LocalDateTime.now(Clock.fixed(时刻, 时区)).minusDays(天数)`。包括夏令时
  // 跳过与重复的时刻、跨月与闰日；Date 只有毫秒，亚毫秒截去
  const cases: [instant: string, zone: string, days: number, java: string, want: string][] = [
    ['2026-03-30T00:30:00Z', 'Europe/Berlin', 1, '2026-03-29T02:30', '2026-03-29 02:30:00.000'],
    ['2026-03-30T00:30:00.123Z', 'Europe/Berlin', 1, '2026-03-29T02:30:00.123456789', '2026-03-29 02:30:00.123'],
    ['2026-10-26T01:30:00Z', 'Europe/Berlin', 1, '2026-10-25T02:30', '2026-10-25 02:30:00.000'],
    ['2026-10-25T00:30:00Z', 'Europe/Berlin', 0, '2026-10-25T02:30', '2026-10-25 02:30:00.000'],
    ['2026-03-31T00:30:00Z', 'Europe/Berlin', 30, '2026-03-01T02:30', '2026-03-01 02:30:00.000'],
    ['2024-03-01T04:00:00Z', 'Asia/Shanghai', 1, '2024-02-29T12:00', '2024-02-29 12:00:00.000'],
    ['2026-01-01T00:00:00.001Z', 'Asia/Shanghai', 14, '2025-12-18T08:00:00.000001', '2025-12-18 08:00:00.001'],
    ['2026-11-02T06:30:00Z', 'America/New_York', 1, '2026-11-01T01:30', '2026-11-01 01:30:00.000'],
    ['2026-03-08T08:30:00Z', 'America/New_York', 1, '2026-03-07T04:30', '2026-03-07 04:30:00.000'],
  ];

  it.each(cases)('%s %s 减 %i 天与 Java 一致（%s）', (instant, zone, days, _java, want) => {
    expect(cleanCutoff(new ZoneClock(zone), new Date(instant), days)).toBe(want);
  });
});
