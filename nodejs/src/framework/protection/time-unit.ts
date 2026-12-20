/**
 * 对应 Java java.util.concurrent.TimeUnit，只保留限流、幂等注解用到的换算。
 */
export type TimeUnit = 'NANOSECONDS' | 'MICROSECONDS' | 'MILLISECONDS' | 'SECONDS' | 'MINUTES' | 'HOURS' | 'DAYS';

const NANOS_PER_UNIT: Readonly<Record<TimeUnit, number>> = {
  NANOSECONDS: 1,
  MICROSECONDS: 1e3,
  MILLISECONDS: 1e6,
  SECONDS: 1e9,
  MINUTES: 6e10,
  HOURS: 3.6e12,
  DAYS: 8.64e13,
};

/** TimeUnit#toSeconds：向零取整（500 毫秒折算为 0 秒）。 */
export function toSeconds(amount: number, unit: TimeUnit): number {
  return Math.trunc((amount * NANOS_PER_UNIT[unit]) / 1e9);
}

/** TimeUnit#toMillis：向零取整。 */
export function toMillis(amount: number, unit: TimeUnit): number {
  return Math.trunc((amount * NANOS_PER_UNIT[unit]) / 1e6);
}
