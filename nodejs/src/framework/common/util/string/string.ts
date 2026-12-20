/**
 * Java、Spring、Hutool 字符串判断的等价实现。JavaScript 的 `\s` 与 `String#trim` 的字符集和 Java 都不同，
 * 对照 Java 行为时统一用这里的函数。
 */

/** Java Character#isWhitespace：空格分隔符（不含不换行空格 U+00A0、U+2007、U+202F）、行与段分隔符、\t\n\u000B\f\r、U+001C–U+001F。 */
export function isJavaWhitespace(codePoint: number): boolean {
  if (codePoint === 0x00a0 || codePoint === 0x2007 || codePoint === 0x202f) {
    return false;
  }
  if ((codePoint >= 0x09 && codePoint <= 0x0d) || (codePoint >= 0x1c && codePoint <= 0x1f)) {
    return true;
  }
  return /^[\p{Zs}\p{Zl}\p{Zp}]$/u.test(String.fromCodePoint(codePoint));
}

/** Java Character#isSpaceChar：Unicode 空格分隔符、行与段分隔符。 */
function isSpaceChar(codePoint: number): boolean {
  return /^[\p{Zs}\p{Zl}\p{Zp}]$/u.test(String.fromCodePoint(codePoint));
}

/** Hutool CharUtil#isBlankChar（5.8.48，含零宽不连字 U+200C）。 */
export function isBlankChar(codePoint: number): boolean {
  return (
    isJavaWhitespace(codePoint) ||
    isSpaceChar(codePoint) ||
    codePoint === 0xfeff ||
    codePoint === 0x202a ||
    codePoint === 0x0000 ||
    codePoint === 0x3164 ||
    codePoint === 0x2800 ||
    codePoint === 0x200c ||
    codePoint === 0x180e
  );
}

/** Hutool StrUtil#trim：去掉首尾的 CharUtil#isBlankChar 字符。 */
export function hutoolTrim(value: string): string {
  const chars = Array.from(value);
  let start = 0;
  let end = chars.length;
  while (start < end && isBlankChar(chars[start]!.codePointAt(0)!)) {
    start++;
  }
  while (end > start && isBlankChar(chars[end - 1]!.codePointAt(0)!)) {
    end--;
  }
  return chars.slice(start, end).join('');
}

/** Hutool JSONUtil#isTypeJSON：StrUtil.trim 后以 `{`、`}` 或 `[`、`]` 包裹（只看首尾字符，不解析），空白串为 false。 */
export function isTypeJson(value: string): boolean {
  const trimmed = hutoolTrim(value);
  if (trimmed.length < 2) {
    return false;
  }
  const first = trimmed[0];
  const last = trimmed[trimmed.length - 1];
  return (first === '{' && last === '}') || (first === '[' && last === ']');
}

/** Spring StringUtils#hasText：至少有一个非 Character#isWhitespace 的字符。 */
export function hasText(value: string | null | undefined): value is string {
  if (value === null || value === undefined) {
    return false;
  }
  for (const char of value) {
    if (!isJavaWhitespace(char.codePointAt(0) ?? 0)) {
      return true;
    }
  }
  return false;
}

/** Hutool StrUtil#isBlank。 */
export function isBlank(value: string | null | undefined): boolean {
  if (value === null || value === undefined) {
    return true;
  }
  for (const char of value) {
    if (!isBlankChar(char.codePointAt(0) ?? 0)) {
      return false;
    }
  }
  return true;
}

/** Hutool StrUtil#isEmpty / Spring 的 null 或空串。 */
export function isEmpty(value: string | null | undefined): boolean {
  return value === null || value === undefined || value === '';
}

/** Java String#trim：去掉首尾不大于 U+0020 的字符。 */
export function javaTrim(value: string): string {
  let start = 0;
  let end = value.length;
  while (start < end && value.charCodeAt(start) <= 0x20) {
    start++;
  }
  while (end > start && value.charCodeAt(end - 1) <= 0x20) {
    end--;
  }
  return value.slice(start, end);
}

/** Spring StringUtils#trimAllWhitespace：去掉全部 Character#isWhitespace 的字符。 */
export function trimAllWhitespace(value: string): string {
  let result = '';
  for (const char of value) {
    if (!isJavaWhitespace(char.codePointAt(0) ?? 0)) {
      result += char;
    }
  }
  return result;
}

/** Java String#length：UTF-16 码元个数（JavaScript 字符串长度同为 UTF-16 码元，直接可比）。 */
export function javaLength(value: string): number {
  return value.length;
}
