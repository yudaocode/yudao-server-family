<?php

declare(strict_types=1);

namespace app\infra\file;

use app\framework\common\exception\ServiceException;
use app\infra\enums\ErrorCode;

/**
 * Java FilePathUtils：文件名、目录与存储路径的合法性，只接受安全的相对路径。
 */
final class FilePathUtils
{
    /** hutool FileNameUtil.SPECIAL_SUFFIX：按两段取的扩展名。 */
    private const array SPECIAL_SUFFIXES = ['tar.bz2', 'tar.Z', 'tar.gz', 'tar.xz'];

    /**
     * hutool FileUtil.extName：最后一个 `.` 之后的部分；倒数两段含 tar.gz 等时取两段；扩展名里有 `/`、`\` 时为空串。
     * 没有 `.` 时为空串。
     */
    public static function extName(string $name): string
    {
        $index = strrpos($name, '.');
        if ($index === false) {
            return '';
        }
        $second = strrpos(substr($name, 0, $index), '.');
        $tail = substr($name, $second === false ? $index : $second + 1);
        foreach (self::SPECIAL_SUFFIXES as $suffix) {
            if (str_contains($tail, $suffix)) {
                return $tail;
            }
        }
        $extension = substr($name, $index + 1);

        return strpbrk($extension, '/\\') === false ? $extension : '';
    }

    /**
     * FilePathUtils#validateFileName：空串原样通过；否则必须是合法路径、不含 `/`，且等于 hutool FileUtil.getName(name)。
     */
    public static function validateFileName(string $name): string
    {
        if ($name === '') {
            return $name;
        }
        if (!self::isPathValid($name) || str_contains($name, '/') || $name !== self::getName($name)) {
            throw ServiceException::of(ErrorCode::filePathInvalid());
        }

        return $name;
    }

    /**
     * FilePathUtils#isDirectoryValid：空串或合法路径。
     */
    public static function isDirectoryValid(?string $directory): bool
    {
        return $directory === null || $directory === '' || self::isPathValid($directory);
    }

    /**
     * FilePathUtils#validatePath：null、空串或不合法时报「文件路径不正确」。
     */
    public static function validatePath(?string $path): string
    {
        if ($path === null || $path === '' || !self::isPathValid($path)) {
            throw ServiceException::of(ErrorCode::filePathInvalid());
        }

        return $path;
    }

    /**
     * FilePathUtils#isPathValid：不能以 `/`、`\` 开头，不能含 `\` 或 NUL；不能是盘符开头（第一个 UTF-16 字符是
     * Character#isLetter 且第二个是 `:`，增补平面字符的第一个码元是代理项，不算字母）；按 `/` 切分后不能有空段、`.`、
     * `..`。Java 另用 Paths.get(path).isAbsolute() 兜底，Unix 上只有 `/` 开头是绝对路径、只有 NUL 抛
     * InvalidPathException，都已在前面排除。字母判定用 PCRE 的 `\p{L}`（Lu、Ll、Lt、Lm、Lo，与 isLetter 的类别相同；
     * Unicode 版本可能与 JDK 17 不同）；不是合法 UTF-8 的文本按不合法处理。
     */
    public static function isPathValid(string $path): bool
    {
        if (str_starts_with($path, '/') || str_starts_with($path, '\\')) {
            return false;
        }
        if (str_contains($path, '\\') || str_contains($path, "\0")) {
            return false;
        }
        $driveLetter = preg_match('/^(?=[\x{0}-\x{FFFF}])\p{L}:/u', $path);
        if ($driveLetter !== 0) {
            return false; // 1 是盘符；false 是非法 UTF-8
        }
        foreach (explode('/', $path) as $segment) {
            if ($segment === '' || $segment === '.' || $segment === '..') {
                return false;
            }
        }

        return true;
    }

    /**
     * hutool FileUtil.getName：去掉结尾的一个 `/` 或 `\` 后，取最后一个分隔符之后的部分。
     */
    public static function getName(string $path): string
    {
        $end = strlen($path);
        if ($end === 0) {
            return $path;
        }
        if ($path[$end - 1] === '/' || $path[$end - 1] === '\\') {
            --$end;
        }
        $begin = 0;
        for ($i = $end - 1; $i >= 0; --$i) {
            if ($path[$i] === '/' || $path[$i] === '\\') {
                $begin = $i + 1;
                break;
            }
        }

        return substr($path, $begin, $end - $begin);
    }
}
