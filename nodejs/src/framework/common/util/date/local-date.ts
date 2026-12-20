/**
 * java.time.LocalDate：只有年、月、日，与时区无关（MySQL DATE 列）。不用 Date 表示：Date 是时刻，按服务端时区取 0 点再输出毫秒，
 * 换一个时区就差几个小时。
 *
 * 响应照 Java 基线 9be291b8 的 YudaoJacksonAutoConfiguration（LocalDateSerializer.INSTANCE，application.yaml 开了
 * write-dates-as-timestamps）输出 `[年, 月, 日]`，见 `framework/web/wire.ts`；写库与比较用 {@link LocalDate#toString}
 * （ISO `yyyy-MM-dd`，同 LocalDate#toString）。年份范围同 Java（±999999999），超出 MySQL DATE 的值写库时由数据库报错。
 */

/** Year.MIN_VALUE、Year.MAX_VALUE。 */
const MIN_YEAR = -999_999_999;
const MAX_YEAR = 999_999_999;
/** ChronoField.EPOCH_DAY 的取值范围（LocalDate.MIN、MAX）。 */
export const MIN_EPOCH_DAY = -365_243_219_162;
export const MAX_EPOCH_DAY = 365_241_780_471;
const DAYS_PER_CYCLE = 146_097;
const DAYS_0000_TO_1970 = DAYS_PER_CYCLE * 5 - (30 * 365 + 7);

function isLeapYear(year: number): boolean {
  return year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
}

function lengthOfMonth(year: number, month: number): number {
  if (month === 2) {
    return isLeapYear(year) ? 29 : 28;
  }
  return month === 4 || month === 6 || month === 9 || month === 11 ? 30 : 31;
}

/** ISO_LOCAL_DATE 的年份（SignStyle.EXCEEDS_PAD，严格解析）：四位不带符号；负数带 `-`；超过四位必须带符号。 */
const ISO_DATE = /^(\d{4}|-\d{4,9}|[+-]\d{5,9})-(\d{2})-(\d{2})$/;

export class LocalDate {
  private constructor(
    readonly year: number,
    readonly month: number,
    readonly day: number,
  ) {}

  /** LocalDate.of：年月日不合法时为 null（Java 抛 DateTimeException）。 */
  static of(year: number, month: number, day: number): LocalDate | null {
    if (
      !Number.isInteger(year) ||
      !Number.isInteger(month) ||
      !Number.isInteger(day) ||
      year < MIN_YEAR ||
      year > MAX_YEAR ||
      month < 1 ||
      month > 12 ||
      day < 1 ||
      day > lengthOfMonth(year, month)
    ) {
      return null;
    }
    return new LocalDate(year, month, day);
  }

  /** LocalDate.ofEpochDay（逐步同 JDK 17 的算法）；超出 EPOCH_DAY 的范围时为 null。 */
  static ofEpochDay(epochDay: number): LocalDate | null {
    if (!Number.isInteger(epochDay) || epochDay < MIN_EPOCH_DAY || epochDay > MAX_EPOCH_DAY) {
      return null;
    }
    let zeroDay = epochDay + DAYS_0000_TO_1970 - 60;
    let adjust = 0;
    if (zeroDay < 0) {
      const adjustCycles = Math.trunc((zeroDay + 1) / DAYS_PER_CYCLE) - 1;
      adjust = adjustCycles * 400;
      zeroDay += -adjustCycles * DAYS_PER_CYCLE;
    }
    const daysBefore = (year: number): number => 365 * year + Math.trunc(year / 4) - Math.trunc(year / 100) + Math.trunc(year / 400);
    let yearEst = Math.trunc((400 * zeroDay + 591) / DAYS_PER_CYCLE);
    let doyEst = zeroDay - daysBefore(yearEst);
    if (doyEst < 0) {
      yearEst--;
      doyEst = zeroDay - daysBefore(yearEst);
    }
    yearEst += adjust;
    const marchMonth0 = Math.trunc((doyEst * 5 + 2) / 153);
    const month = ((marchMonth0 + 2) % 12) + 1;
    const day = doyEst - Math.trunc((marchMonth0 * 306 + 5) / 10) + 1;
    yearEst += Math.trunc(marchMonth0 / 10);
    return new LocalDate(yearEst, month, day);
  }

  /** LocalDate.parse(text)（ISO_LOCAL_DATE，STRICT）：不合法时为 null。 */
  static parse(text: string): LocalDate | null {
    const match = ISO_DATE.exec(text);
    if (match === null) {
      return null;
    }
    const [, year, month, day] = match as unknown as [string, string, string, string];
    return LocalDate.of(Number(year), Number(month), Number(day));
  }

  /** LocalDate#toString：年份绝对值小于 1000 补到四位（负数带 `-`），大于 9999 带 `+`。 */
  toString(): string {
    const { year } = this;
    let text: string;
    if (Math.abs(year) < 1000) {
      text = `${year < 0 ? '-' : ''}${String(Math.abs(year)).padStart(4, '0')}`;
    } else {
      text = year > 9999 ? `+${year}` : String(year);
    }
    return `${text}-${String(this.month).padStart(2, '0')}-${String(this.day).padStart(2, '0')}`;
  }

  /** LocalDateSerializer（时间戳形式）：`[年, 月, 日]`。 */
  toWire(): [number, number, number] {
    return [this.year, this.month, this.day];
  }
}
