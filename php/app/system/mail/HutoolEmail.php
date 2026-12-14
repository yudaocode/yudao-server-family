<?php

declare(strict_types=1);

namespace app\system\mail;

/**
 * Hutool 5.8.48 `Validator.isEmail`：整串匹配 RegexPool.EMAIL（PatternPool.EMAIL 带 CASE_INSENSITIVE、没有 UNICODE_CASE，只按
 * ASCII 忽略大小写）。正则逐字取自 Go `mail/email.go`：字符类里写 a-zA-Z、不用 /u，非 ASCII 字节一律不匹配；结尾用 `\z`
 * （PCRE 的 `$` 会放过结尾的换行）。对照 5039 条 Hutool 实跑样本（`tests/fixtures/system/mail/hutool_is_email.tsv`）。
 */
final class HutoolEmail
{
    private const string PATTERN = '/^(?:(?:[a-zA-Z0-9!#$%&\'*+\/=?^_`{|}~-]+(?:\.[a-zA-Z0-9!#$%&\'*+\/=?^_`{|}~-]+)*|"(?:[\x01-\x08\x0b\x0c\x0e-\x1f\x21\x23-\x5b\x5d-\x7f]|\\\\[\x01-\x09\x0b\x0c\x0e-\x7f])*")@(?:(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?\.)+[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?|\[(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?|[a-zA-Z0-9-]*[a-zA-Z0-9]:(?:[\x01-\x08\x0b\x0c\x0e-\x1f\x21-\x5a\x53-\x7f]|\\\\[\x01-\x09\x0b\x0c\x0e-\x7f])+)\]))\z/';

    public static function isEmail(string $value): bool
    {
        return preg_match(self::PATTERN, $value) === 1;
    }
}
