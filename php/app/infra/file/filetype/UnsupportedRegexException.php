<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * Java 正则里本包翻译器不支持的构造（反向引用、环视、占有量词等），由调用方改走手写的等价匹配。
 */
final class UnsupportedRegexException extends \RuntimeException {}
