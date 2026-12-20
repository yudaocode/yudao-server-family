<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * Tika 的 Patterns：按文件名识别类型。匹配顺序是整名精确匹配、`*.ext` 扩展名（最长优先）、
 * 复杂 glob/正则（按长度降序）。
 */
final class Patterns
{
    /** @var array<string, MimeType> */
    private array $names = [];

    /** @var array<string, MimeType> */
    private array $extensions = [];

    /** @var array<string, GlobEntry> */
    private array $globs = [];

    /** @var list<GlobEntry> 对应 Java 的 TreeMap<String, MimeType>(LengthComparator)，在载入结束后排序一次 */
    private array $sortedGlobs = [];

    private int $minExtLen = 2147483647;

    private int $maxExtLen = 0;

    public function __construct(private readonly MediaTypeRegistry $registry) {}

    /**
     * Patterns.add：$isJavaRegex 为真时按正则登记；否则无通配符的是文件名，形如 `*.ext` 的是扩展名，
     * 其它通配符先编译成正则。同名冲突时更具体（子类型）的覆盖父类型，无法判断时报错。
     */
    public function add(string $pattern, bool $isJavaRegex, MimeType $t): void
    {
        if ($isJavaRegex) {
            $this->addGlob($pattern, $t);

            return;
        }
        if (strpbrk($pattern, '*?[') === false) {
            $this->addName($pattern, $t);

            return;
        }
        if (str_starts_with($pattern, '*') && strpbrk(substr($pattern, 1), '*?[') === false) {
            $ext = substr($pattern, 1);
            $this->addExtension($ext, $t);
            $t->addExtension($ext);

            return;
        }
        $this->addGlob(self::compileGlob($pattern), $t);
    }

    /**
     * @return array{0: bool, 1: bool} [replace, ignore]
     */
    private function replaceable(?MimeType $previous, MimeType $t): array
    {
        if ($previous === null || $this->registry->isSpecializationOf($previous->typ, $t->typ)) {
            return [true, false];
        }
        if ($previous === $t || $this->registry->isSpecializationOf($t->typ, $previous->typ)) {
            return [false, true];
        }

        return [false, false];
    }

    private function addName(string $name, MimeType $t): void
    {
        [$replace, $ignore] = $this->replaceable($this->names[$name] ?? null, $t);
        if ($replace) {
            $this->names[$name] = $t;
        } elseif (!$ignore) {
            throw new \RuntimeException('filetype: Conflicting name pattern: ' . $name);
        }
    }

    private function addExtension(string $ext, MimeType $t): void
    {
        [$replace, $ignore] = $this->replaceable($this->extensions[$ext] ?? null, $t);
        if ($replace) {
            $this->extensions[$ext] = $t;
            $n = StringUtils::javaLength($ext);
            $this->minExtLen = min($this->minExtLen, $n);
            $this->maxExtLen = max($this->maxExtLen, $n);
        } elseif (!$ignore) {
            throw new \RuntimeException('filetype: Conflicting extension pattern: ' . $ext);
        }
    }

    private function addGlob(string $glob, MimeType $t): void
    {
        $existing = $this->globs[$glob] ?? null;
        [$replace, $ignore] = $this->replaceable($existing?->typ, $t);
        if ($replace) {
            if ($existing !== null) {
                $existing->typ = $t;
            } else {
                $this->globs[$glob] = new GlobEntry($glob, RegexUtils::compile($glob, true, true), $t);
            }
        } elseif (!$ignore) {
            throw new \RuntimeException('filetype: Conflicting glob pattern: ' . $glob);
        }
    }

    /**
     * 在全部登记完成后固定 glob 的匹配顺序：键更长的在前，等长按字典序。
     */
    public function finish(): void
    {
        $globs = array_values($this->globs);
        usort($globs, static function (GlobEntry $a, GlobEntry $b): int {
            $d = StringUtils::javaLength($b->key) - StringUtils::javaLength($a->key);

            return $d !== 0 ? $d : StringUtils::compare($a->key, $b->key);
        });
        $this->sortedGlobs = $globs;
    }

    /**
     * Patterns.matches：没有匹配返回 null。$name 必须是合法 UTF-8。
     */
    public function matches(string $name): ?MimeType
    {
        if (isset($this->names[$name])) {
            return $this->names[$name];
        }
        $ascii = StringUtils::isAscii($name);
        $units = $ascii ? null : StringUtils::utf16Units($name);
        $total = $units === null ? strlen($name) : count($units);
        $maxLen = min($this->maxExtLen, $total);
        for ($len = $maxLen; $len >= $this->minExtLen; $len--) {
            $suffix = $units === null ? substr($name, -$len) : StringUtils::fromUtf16Units(array_slice($units, -$len));
            if (isset($this->extensions[$suffix])) {
                return $this->extensions[$suffix];
            }
        }
        foreach ($this->sortedGlobs as $entry) {
            if ($entry->regex->matches($name)) {
                return $entry->typ;
            }
        }

        return null;
    }

    /**
     * Patterns.compile：通配符转 Java 正则，`?` 是任意单字符，`*` 是任意串，正则元字符转义，首尾加 \A \z。
     */
    public static function compileGlob(string $glob): string
    {
        $b = '\A';
        foreach (StringUtils::codePoints($glob) as $ch) {
            if ($ch === 0x3F) {
                $b .= '.';
            } elseif ($ch === 0x2A) {
                $b .= '.*';
            } else {
                if ($ch < 0x80 && str_contains('\[]^.-$+(){}|', chr($ch))) {
                    $b .= '\\';
                }
                $b .= StringUtils::chr($ch);
            }
        }

        return $b . '\z';
    }

    /**
     * @return array<string, MimeType>
     */
    public function names(): array
    {
        return $this->names;
    }

    /**
     * @return array<string, MimeType>
     */
    public function extensions(): array
    {
        return $this->extensions;
    }

    /**
     * @return list<GlobEntry>
     */
    public function sortedGlobs(): array
    {
        return $this->sortedGlobs;
    }

    public function minExtLen(): int
    {
        return $this->minExtLen;
    }

    public function maxExtLen(): int
    {
        return $this->maxExtLen;
    }
}
