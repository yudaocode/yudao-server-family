/**
 * Hutool Validator#isEmail：整串匹配 RegexPool.EMAIL（Hutool 5.8.48）。
 *
 * PatternPool.EMAIL 带 CASE_INSENSITIVE、没有 UNICODE_CASE，只按 ASCII 忽略大小写；这里不用 `i` 标志，把字符类里的 a-z
 * 写成 a-zA-Z（同 Go email.go）。字符类都限定在 ASCII 之内，非 ASCII 字符一律不匹配。期望值来自 Hutool 实跑
 * （testdata/hutool_is_email.tsv，与 Go 共用同一份样本）。
 */
const ATEXT = "[a-zA-Z0-9!#$%&'*+/=?^_`{|}~-]";
const EMAIL_PATTERN = new RegExp(
  '^(?:(?:' +
    `${ATEXT}+(?:\\.${ATEXT}+)*` +
    '|"(?:[\\x01-\\x08\\x0b\\x0c\\x0e-\\x1f\\x21\\x23-\\x5b\\x5d-\\x7f]|\\\\[\\x01-\\x09\\x0b\\x0c\\x0e-\\x7f])*")' +
    '@(?:(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?\\.)+[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?' +
    '|\\[(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?' +
    '|[a-zA-Z0-9-]*[a-zA-Z0-9]:(?:[\\x01-\\x08\\x0b\\x0c\\x0e-\\x1f\\x21-\\x5a\\x53-\\x7f]|\\\\[\\x01-\\x09\\x0b\\x0c\\x0e-\\x7f])+)\\]))$',
);

/** Hutool Validator#isEmail。 */
export function isHutoolEmail(value: string): boolean {
  return EMAIL_PATTERN.test(value);
}
