<?php

declare(strict_types=1);

namespace app\infra\codegen\meta;

use app\infra\codegen\CodegenBuilder;

/**
 * 代码生成用到的 hutool 5.8.48 字符串工具（CharSequenceUtil、NamingCase）与 MyBatis Plus NamingStrategy（同 Go
 * `infra/codegen/naming.go`）。按字符（Unicode 码点）处理；大小写转换只做单字符映射，映射成多个字符时保持原字符
 * （Java Character#toUpperCase 的单字符语义）。
 */
final class CodegenNaming
{
    /**
     * hutool upperFirst：首字符转大写。
     */
    public static function upperFirst(string $text): string
    {
        if ($text === '') {
            return '';
        }
        $first = mb_substr($text, 0, 1, 'UTF-8');

        return self::upperChar($first) . substr($text, strlen($first));
    }

    /**
     * hutool lowerFirst：首字符转小写。
     */
    public static function lowerFirst(string $text): string
    {
        if ($text === '') {
            return '';
        }
        $first = mb_substr($text, 0, 1, 'UTF-8');

        return self::lowerChar($first) . substr($text, strlen($first));
    }

    /**
     * hutool removePrefix：区分大小写地去掉前缀。
     */
    public static function removePrefix(string $text, string $prefix): string
    {
        return $prefix !== '' && str_starts_with($text, $prefix) ? substr($text, strlen($prefix)) : $text;
    }

    /**
     * hutool equalsIgnoreCase。
     */
    public static function equalsIgnoreCase(string $a, string $b): bool
    {
        return mb_strtolower($a, 'UTF-8') === mb_strtolower($b, 'UTF-8');
    }

    /**
     * hutool endWithIgnoreCase。
     */
    public static function endsWithIgnoreCase(string $text, string $suffix): bool
    {
        return str_ends_with(mb_strtolower($text, 'UTF-8'), mb_strtolower($suffix, 'UTF-8'));
    }

    /**
     * hutool removeSuffixIgnoreCase。
     */
    public static function removeSuffixIgnoreCase(string $text, string $suffix): string
    {
        if ($suffix !== '' && self::endsWithIgnoreCase($text, $suffix)) {
            return mb_substr($text, 0, mb_strlen($text, 'UTF-8') - mb_strlen($suffix, 'UTF-8'), 'UTF-8');
        }

        return $text;
    }

    /**
     * hutool subBefore(text, sep, false)：第一个分隔符之前；没有分隔符时为原串。
     */
    public static function subBefore(string $text, string $separator): string
    {
        $index = strpos($text, $separator);

        return $index === false ? $text : substr($text, 0, $index);
    }

    /**
     * hutool subAfter(text, sep, false)：第一个分隔符之后；没有分隔符时为空串。
     */
    public static function subAfter(string $text, string $separator): string
    {
        $index = strpos($text, $separator);

        return $index === false ? '' : substr($text, $index + strlen($separator));
    }

    /**
     * hutool toCamelCase(text, '_')：不含 `_` 时原样返回；否则 `_` 之后的字符大写，其余小写，丢弃 `_`。
     */
    public static function toCamelCase(string $text): string
    {
        if (!str_contains($text, '_')) {
            return $text;
        }
        $out = '';
        $upper = false;
        foreach (self::chars($text) as $char) {
            if ($char === '_') {
                $upper = true;
            } elseif ($upper) {
                $out .= self::upperChar($char);
                $upper = false;
            } else {
                $out .= self::lowerChar($char);
            }
        }

        return $out;
    }

    /**
     * hutool NamingCase#toSymbolCase：驼峰转分隔符形式，连续大写按专有名词保留（`ABCDef` → `ABC_def`）。
     */
    public static function toSymbolCase(string $text, string $symbol): string
    {
        $chars = self::chars($text);
        $count = count($chars);
        $out = '';
        foreach ($chars as $i => $char) {
            if (self::isUpper($char)) {
                $hasNext = $i + 1 < $count;
                $next = $hasNext ? $chars[$i + 1] : '';
                $nextLowerOrNone = !$hasNext || self::isLower($next);
                if ($i === 0 || $chars[$i - 1] === $symbol) {
                    if ($nextLowerOrNone) {
                        $char = self::lowerChar($char);
                    }
                } elseif (self::isLower($chars[$i - 1])) {
                    $out .= $symbol;
                    if ($nextLowerOrNone || ctype_digit($next)) {
                        $char = self::lowerChar($char);
                    }
                } elseif ($hasNext && self::isLower($next)) {
                    $out .= $symbol;
                    $char = self::lowerChar($char);
                }
            }
            $out .= $char;
        }

        return $out;
    }

    /**
     * hutool toUnderlineCase。
     */
    public static function toUnderlineCase(string $text): string
    {
        return self::toSymbolCase($text, '_');
    }

    /**
     * CodegenBuilder#sanitizeComment：英文双引号、单引号换成中文引号。
     */
    public static function sanitizeComment(string $comment): string
    {
        return strtr($comment, ['"' => '“', "'" => '‘']);
    }

    /**
     * hutool StrUtil.count：不重叠的出现次数。
     */
    public static function countOf(string $text, string $needle): int
    {
        return $needle === '' ? 0 : substr_count($text, $needle);
    }

    /**
     * yudao StrUtils.removeLineContains：按 `\n` 切分（Java split 丢弃末尾空串），去掉包含指定内容的行。
     */
    public static function removeLineContains(string $content, string $sequence): string
    {
        if ($content === '' || $sequence === '') {
            return $content;
        }
        $lines = explode("\n", $content);
        while ($lines !== [] && end($lines) === '') {
            array_pop($lines);
        }

        return implode("\n", array_filter($lines, static fn(string $line): bool => !str_contains($line, $sequence)));
    }

    /**
     * MyBatis Plus NamingStrategy#underlineToCamel：全大写（含数字、`_`、`/`）或同时含大写与 `_`/`/` 时先整体转小写，
     * 再按 `_` 切分、去掉空段，第一段首字母小写、其余段首字母大写。
     */
    public static function underlineToCamel(string $name): string
    {
        if (trim($name) === '') {
            return '';
        }
        $capitalMode = preg_match('/^[A-Z0-9_\/]*$/', $name) === 1;
        $hasUpper = preg_match('/[A-Z]/', $name) === 1;
        $hasSeparator = strpbrk($name, '_/') !== false;
        if ($capitalMode || ($hasUpper && $hasSeparator)) {
            $name = strtolower($name);
        }
        $out = '';
        foreach (explode('_', $name) as $part) {
            if (trim($part) === '') {
                continue;
            }
            $out .= $out === '' ? self::lowerFirst($part) : self::upperFirst($part);
        }

        return $out;
    }

    /**
     * Java String#compareTo：按 UTF-16 码元比较（UTF-16BE 的字节序与码元序一致）。
     */
    public static function javaCompare(string $a, string $b): int
    {
        return strcmp(mb_convert_encoding($a, 'UTF-16BE', 'UTF-8'), mb_convert_encoding($b, 'UTF-16BE', 'UTF-8'));
    }

    /**
     * @return list<string>
     */
    private static function chars(string $text): array
    {
        return mb_str_split($text, 1, 'UTF-8');
    }

    private static function upperChar(string $char): string
    {
        $upper = mb_strtoupper($char, 'UTF-8');

        return mb_strlen($upper, 'UTF-8') === 1 ? $upper : $char;
    }

    private static function lowerChar(string $char): string
    {
        $lower = mb_strtolower($char, 'UTF-8');

        return mb_strlen($lower, 'UTF-8') === 1 ? $lower : $char;
    }

    private static function isUpper(string $char): bool
    {
        return preg_match('/^\p{Lu}$/u', $char) === 1;
    }

    private static function isLower(string $char): bool
    {
        return preg_match('/^\p{Ll}$/u', $char) === 1;
    }
}
