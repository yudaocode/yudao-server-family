<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * Tika 的 MediaTypeRegistry：记录别名与「子类 -> 父类」继承关系。
 * 键都是规范化后的类型字符串（含参数），与 Java 里以 MediaType 做键等价。
 */
final class MediaTypeRegistry
{
    /** 防御继承环：Java 遇到环会栈溢出，这里按不是特化关系处理。 */
    private const int MAX_SUPER_TYPE_DEPTH = 256;

    /** @var array<string, MediaType> */
    private array $registry = [];

    /** @var array<string, MediaType> */
    private array $inheritance = [];

    public function addType(MediaType $t): void
    {
        $this->registry[$t->str] = $t;
    }

    /**
     * 把 $alias 登记为 $t 的别名。
     */
    public function addAlias(MediaType $t, MediaType $alias): void
    {
        $this->registry[$alias->str] = $t;
    }

    public function addSuperType(MediaType $t, MediaType $supertype): void
    {
        $this->inheritance[$t->str] = $supertype;
    }

    /**
     * 登记表（别名或类型名 -> 规范类型），供模型转储使用。
     *
     * @return array<string, MediaType>
     */
    public function entries(): array
    {
        return $this->registry;
    }

    /**
     * 把别名换成规范类型，保留参数。
     */
    public function normalize(MediaType $t): MediaType
    {
        $canonical = $this->registry[$t->baseType()->str] ?? null;
        if ($canonical === null) {
            return $t;
        }
        if ($t->hasParameters()) {
            return MediaType::withParams($canonical, $t->params);
        }

        return $canonical;
    }

    /**
     * isSpecializationOf(a, b)：a 是 b 的真子类型。
     */
    public function isSpecializationOf(MediaType $a, MediaType $b): bool
    {
        $current = $this->getSupertype($a);
        for ($depth = 0; $current !== null && $depth <= self::MAX_SUPER_TYPE_DEPTH; $depth++) {
            if ($current->equals($b)) {
                return true;
            }
            $current = $this->getSupertype($current);
        }

        return false;
    }

    /**
     * getSupertype：先查显式继承，再按参数、+xml、+zip、text/*、*empty* 的隐式规则，最后都归到 application/octet-stream。
     */
    public function getSupertype(MediaType $t): ?MediaType
    {
        if (isset($this->inheritance[$t->str])) {
            return $this->inheritance[$t->str];
        }
        $subtype = $t->subtype();
        if ($t->hasParameters()) {
            return $t->baseType();
        }
        if (str_ends_with($subtype, '+xml')) {
            return MediaType::applicationXml();
        }
        if (str_ends_with($subtype, '+zip')) {
            return MediaType::applicationZip();
        }
        if ($t->typeName() === 'text' && !MediaType::textPlain()->equals($t)) {
            return MediaType::textPlain();
        }
        if (str_contains($t->typeName(), 'empty') && !MediaType::empty()->equals($t)) {
            return MediaType::empty();
        }
        if (!MediaType::octetStream()->equals($t)) {
            return MediaType::octetStream();
        }

        return null;
    }
}
