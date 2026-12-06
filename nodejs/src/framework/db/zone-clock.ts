/**
 * datetime 列与 Java LocalDateTime 的换算（根规范第 4、5 节）：库里存服务端时区的本地时间，
 * 时区来自显式配置（YUDAO_TIME_ZONE，默认 Asia/Shanghai，与对照的 Java 服务一致），不依赖进程的 TZ。
 *
 * mysql2 以 `dateStrings` 读出原文，这里按配置的时区换算成 Date；写入时把 Date 格式化成该时区的本地时间文本。
 */

const LOCAL_DATE_TIME = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?$/;

export class ZoneClock {
  private readonly formatter: Intl.DateTimeFormat;

  constructor(readonly timeZone: string) {
    this.formatter = new Intl.DateTimeFormat('en-US', {
      timeZone,
      hourCycle: 'h23',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    });
  }

  /** 时区是否可用（构造时 Intl 已校验，这里给配置加载用）。 */
  static isValidZone(timeZone: string): boolean {
    try {
      new Intl.DateTimeFormat('en-US', { timeZone });
      return true;
    } catch {
      return false;
    }
  }

  /** Date 在本时区的本地时间文本 `yyyy-MM-dd HH:mm:ss.SSS`（写入 datetime 列，MySQL 按列精度舍入，同 Java）。 */
  format(date: Date): string {
    const parts = this.parts(date.getTime());
    const millis = String(((date.getTime() % 1000) + 1000) % 1000).padStart(3, '0');
    return `${parts.year}-${pad(parts.month)}-${pad(parts.day)} ${pad(parts.hour)}:${pad(parts.minute)}:${pad(parts.second)}.${millis}`;
  }

  /** 本地时间文本按本时区换算成 Date；格式不对时抛错。夏令时重叠取较早的时刻，缺口向后顺延（同 java.time 的默认）。 */
  parse(text: string): Date {
    const match = LOCAL_DATE_TIME.exec(text);
    if (!match) {
      throw new Error(`无法解析的时间：${text}`);
    }
    const [, y, mo, d, h, mi, s, fraction] = match;
    const millis = fraction ? Number(fraction.padEnd(3, '0').slice(0, 3)) : 0;
    const naive = Date.UTC(Number(y), Number(mo) - 1, Number(d), Number(h), Number(mi), Number(s), millis);
    const day = 86_400_000;
    const before = this.offsetAt(naive - day);
    const candidates = [before, this.offsetAt(naive), this.offsetAt(naive + day)]
      .map((offset) => naive - offset)
      .filter((instant) => this.offsetAt(instant) === naive - instant);
    if (candidates.length > 0) {
      return new Date(Math.min(...candidates));
    }
    // 落在夏令时缺口：按缺口前的偏移换算，相当于本地时间顺延缺口的长度（ZonedDateTime#ofLocal）
    return new Date(naive - before);
  }

  /** 某一时刻本时区相对 UTC 的偏移（毫秒）。 */
  private offsetAt(epochMillis: number): number {
    const parts = this.parts(epochMillis);
    const asUtc = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second);
    return asUtc - Math.floor(epochMillis / 1000) * 1000;
  }

  private parts(epochMillis: number): {
    year: number;
    month: number;
    day: number;
    hour: number;
    minute: number;
    second: number;
  } {
    const values: Record<string, number> = {};
    for (const part of this.formatter.formatToParts(new Date(epochMillis))) {
      if (part.type !== 'literal') {
        values[part.type] = Number(part.value);
      }
    }
    return {
      year: values.year ?? 0,
      month: values.month ?? 1,
      day: values.day ?? 1,
      hour: values.hour ?? 0,
      minute: values.minute ?? 0,
      second: values.second ?? 0,
    };
  }
}

function pad(value: number): string {
  return String(value).padStart(2, '0');
}
