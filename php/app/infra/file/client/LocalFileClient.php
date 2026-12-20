<?php

declare(strict_types=1);

namespace app\infra\file\client;

use app\infra\file\FilePathUtils;
use app\infra\file\FileUrls;

/**
 * Java LocalFileClient：文件写在 basePath 下，同一路径直接覆盖。
 *
 * 路径先经 FilePathUtils::validatePath 限定为不含空段、`.`、`..` 的相对路径；basePath 照 Java
 * `Paths.get(basePath).toAbsolutePath().normalize()`（相对路径按进程工作目录，按字面规范化）。防御性收紧（同 Go 用
 * os.Root 的意图）：读写删之前按 realpath 检查实际落点仍在 basePath 之内，经符号链接走出 basePath 时按系统异常拒绝；
 * PHP 没有 openat 一类的接口，检查与打开之间被替换成符号链接的竞态不在防护范围内。
 */
final readonly class LocalFileClient implements FileClient
{
    use NoPresign;

    public function __construct(
        private int $configId,
        private string $basePath,
        private ?string $domain,
    ) {}

    public function id(): int
    {
        return $this->configId;
    }

    /**
     * LocalFileClient#upload：自动建父目录，覆盖同名文件。内容先写到同目录的临时文件 `.upload.{随机}.tmp`，写完再改名
     * 替换，写入失败时不留半截文件、原有内容不变（Java FileUtil.writeBytes 直接截断原文件再写，同 Go 的收紧）。
     */
    public function upload(string $content, string $path, string $type, ?int $operator): string
    {
        $base = $this->base();
        $target = $base . '/' . FilePathUtils::validatePath($path);
        $directory = dirname($target);
        if (!is_dir($directory)) {
            // 先建 basePath，再确认已存在的最近一级祖先仍在 basePath 之内，才逐级建子目录：不经符号链接在外面建目录
            self::makeDirectory($base);
            $this->assertInside($base, self::existingAncestor($base, $directory));
            self::makeDirectory($directory);
        }
        $this->assertInside($base, $directory);
        $temp = self::createTemp($directory);
        try {
            if (file_put_contents($temp, $content) !== strlen($content) || !rename($temp, $target)) {
                throw new \RuntimeException('写入本地存储失败');
            }
        } finally {
            if (is_file($temp)) {
                @unlink($temp);
            }
        }

        return FileUrls::format($this->domain, $this->configId, $path);
    }

    /**
     * LocalFileClient#delete（hutool FileUtil.del）：文件或目录（递归）都删除，不存在时不报错；符号链接只删链接本身，
     * 不跟随。
     */
    public function delete(string $path): void
    {
        $base = $this->base();
        $target = $base . '/' . FilePathUtils::validatePath($path);
        if (!is_dir(dirname($target)) || (!file_exists($target) && !is_link($target))) {
            return;
        }
        $this->assertInside($base, dirname($target));
        self::remove($target);
    }

    /**
     * LocalFileClient#getStream：不存在或不是普通文件（如目录）时返回 null。
     */
    public function open(string $path): mixed
    {
        $base = $this->base();
        $target = $base . '/' . FilePathUtils::validatePath($path);
        $real = realpath($target);
        if ($real === false) {
            return null;
        }
        $this->assertInside($base, $real);
        if (!is_file($real)) {
            return null;
        }
        $stream = fopen($real, 'rb');
        if ($stream === false) {
            throw new \RuntimeException('打开本地存储文件失败');
        }

        return $stream;
    }

    /**
     * basePath 的绝对、规范化路径（照 Paths#toAbsolutePath + normalize，按字面处理 `.`、`..`，不解析符号链接）。
     */
    public function base(): string
    {
        $path = str_starts_with($this->basePath, '/') ? $this->basePath : (getcwd() ?: '/') . '/' . $this->basePath;
        $segments = [];
        foreach (explode('/', $path) as $segment) {
            if ($segment === '' || $segment === '.') {
                continue;
            }
            if ($segment === '..') {
                array_pop($segments);
                continue;
            }
            $segments[] = $segment;
        }

        return '/' . implode('/', $segments);
    }

    /**
     * path（须已存在）的实际位置在 basePath 的实际位置之内（含其本身）。
     */
    private function assertInside(string $base, string $path): void
    {
        $realBase = realpath($base);
        $real = realpath($path);
        if ($realBase === false || $real === false) {
            throw new \RuntimeException('本地存储路径不存在');
        }
        if ($real !== $realBase && !str_starts_with($real, rtrim($realBase, '/') . '/')) {
            throw new \RuntimeException('本地存储路径越出 basePath');
        }
    }

    private static function makeDirectory(string $directory): void
    {
        if (!is_dir($directory) && !@mkdir($directory, 0o755, true) && !is_dir($directory)) {
            throw new \RuntimeException('创建本地存储目录失败');
        }
    }

    /**
     * directory（在 base 之下）最近一级已存在的祖先，至多到 base 本身。
     */
    private static function existingAncestor(string $base, string $directory): string
    {
        while ($directory !== $base && !file_exists($directory) && !is_link($directory)) {
            $parent = dirname($directory);
            if ($parent === $directory) {
                break;
            }
            $directory = $parent;
        }

        return $directory;
    }

    /**
     * 在目录里独占创建临时文件，与目标同一文件系统，改名是原子替换；临时名长度固定（28 字节），不随目标文件名变长。
     */
    private static function createTemp(string $directory): string
    {
        for ($i = 0; $i < 10; ++$i) {
            $name = $directory . '/.upload.' . bin2hex(random_bytes(8)) . '.tmp';
            $handle = @fopen($name, 'xb');
            if ($handle !== false) {
                fclose($handle);

                return $name;
            }
            if (!file_exists($name)) {
                break;
            }
        }
        throw new \RuntimeException('写入本地存储失败：无法创建临时文件');
    }

    private static function remove(string $path): void
    {
        if (is_link($path) || !is_dir($path)) {
            if (!@unlink($path) && (file_exists($path) || is_link($path))) {
                throw new \RuntimeException('删除本地存储文件失败');
            }

            return;
        }
        $entries = scandir($path);
        if ($entries === false) {
            throw new \RuntimeException('读取本地存储目录失败');
        }
        foreach ($entries as $entry) {
            if ($entry !== '.' && $entry !== '..') {
                self::remove($path . '/' . $entry);
            }
        }
        if (!@rmdir($path) && is_dir($path)) {
            throw new \RuntimeException('删除本地存储目录失败');
        }
    }
}
