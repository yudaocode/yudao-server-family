<?php

declare(strict_types=1);

namespace app\framework\db;

/**
 * Java `List<String>` + StringListTypeHandler 的列：库里存逗号连接的文本。邮件日志的收件人、租户的域名共用。
 */
final class StringList
{
    /**
     * StringListTypeHandler#getResult：NULL 为 null；否则按逗号拆分、去掉首尾的 Hutool 空白（CharUtil.isBlankChar）并丢弃
     * 空项（StrUtil.splitTrim）。
     *
     * @return list<string>|null
     */
    public static function split(?string $text): ?array
    {
        if ($text === null) {
            return null;
        }
        $blank = '[\t\n\x{0B}\f\r\x{1C}-\x{1F}\p{Zs}\p{Zl}\p{Zp}\x{FEFF}\x{202A}\x{0000}\x{3164}\x{2800}\x{200C}\x{180E}]';
        $list = [];
        foreach (explode(',', $text) as $item) {
            $trimmed = preg_replace('/^' . $blank . '+|' . $blank . '+\z/u', '', $item) ?? $item;
            if ($trimmed !== '') {
                $list[] = $trimmed;
            }
        }

        return $list;
    }
}
