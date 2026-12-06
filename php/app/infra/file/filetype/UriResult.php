<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * java.net.URI 一次成功解析的结果：scheme 与按 UTF-8 解码后的 path（getPath）。
 * 不透明 URI（如 `a:b.png`）没有 path，没有 scheme 的相对 URI 没有 scheme。
 */
final class UriResult
{
    public function __construct(
        public readonly ?string $scheme,
        public readonly ?string $path,
    ) {}
}
