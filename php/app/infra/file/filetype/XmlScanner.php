<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * 在解码后的字符序列上解析序言与根元素的起始标签，近似 Xerces 的致命错误行为。
 * 失败时抛出 XmlParseException；序列之后还有非法字节（badTail）而解析读到末尾时，说明解析器会撞上字符转换错误。
 */
final class XmlScanner
{
    private const string XML_NS = 'http://www.w3.org/XML/1998/namespace';

    private const string XMLNS_NS = 'http://www.w3.org/2000/xmlns/';

    private int $pos = 0;

    private readonly int $len;

    private bool $hasDoctype = false;

    /** DOCTYPE 带 SYSTEM 或 PUBLIC 时，解析器不会因未声明的实体报致命错误。 */
    private bool $externalDtd = false;

    /**
     * 内部子集声明的通用实体：true 表示可以出现在属性值里（内部实体且不含 `<`），false 表示外部或含 `<`，引用它是致命错误。
     *
     * @var array<string, bool>
     */
    private array $entities = [];

    /** @var array<string, string> 声明过的参数实体的替换文本 */
    private array $peValues = [];

    /** XML 1.1：允许 `xmlns:p=""`，不接受以冒号开头的元素名。 */
    private bool $version11 = false;

    /** `standalone="yes"` 时，即使有外部子集，未声明的实体引用也是致命错误。 */
    private bool $standalone = false;

    /**
     * @param list<int> $r 解码后的字符（码点）
     */
    public function __construct(
        private readonly array $r,
        private readonly int $kind,
        private readonly bool $badTail,
    ) {
        $this->len = count($r);
    }

    /**
     * 解析序言与根元素，返回 [命名空间, 本地名]。
     *
     * @return array{0: string, 1: string}
     */
    public function parse(): array
    {
        try {
            return $this->parseDocument();
        } catch (XmlParseException $e) {
            if ($this->badTail && $this->pos >= $this->len) {
                // 解析在非法字节处被迫停下：Tika 把数据截半后重试
                throw new XmlParseException(true);
            }
            throw $e;
        }
    }

    private function fail(): XmlParseException
    {
        return new XmlParseException($this->pos >= $this->len && $this->badTail);
    }

    private function fatal(): XmlParseException
    {
        return new XmlParseException(false);
    }

    private function at(int $offset): int
    {
        return $this->r[$this->pos + $offset] ?? -1;
    }

    private function hasPrefix(string $p): bool
    {
        for ($i = 0, $n = strlen($p); $i < $n; $i++) {
            if ($this->at($i) !== ord($p[$i])) {
                return false;
            }
        }

        return true;
    }

    private static function isSpace(int $r): bool
    {
        return $r === 0x20 || $r === 0x09 || $r === 0x0D || $r === 0x0A;
    }

    private static function isXmlChar(int $r): bool
    {
        return $r === 0x9 || $r === 0xA || $r === 0xD || ($r >= 0x20 && $r <= 0xD7FF) || ($r >= 0xE000 && $r <= 0xFFFD)
            || ($r >= 0x10000 && $r <= 0x10FFFF);
    }

    /**
     * 名字的起始字符。XML 1.0 下 Xerces 用 XMLChar 的字符表（第 2 版的字母定义，Unicode 2.0 时代），
     * 补充平面的字符不算；XML 1.1 下用第 5 版的区间表。
     */
    private function isNameStart(int $r): bool
    {
        if (!$this->version11) {
            return (XmlCharTable::flags($r) & XmlCharTable::MASK_NAME_START) !== 0;
        }

        return $r === 0x3A || $r === 0x5F || ($r >= 0x41 && $r <= 0x5A) || ($r >= 0x61 && $r <= 0x7A) || ($r >= 0xC0 && $r <= 0xD6)
            || ($r >= 0xD8 && $r <= 0xF6) || ($r >= 0xF8 && $r <= 0x2FF) || ($r >= 0x370 && $r <= 0x37D) || ($r >= 0x37F && $r <= 0x1FFF)
            || ($r >= 0x200C && $r <= 0x200D) || ($r >= 0x2070 && $r <= 0x218F) || ($r >= 0x2C00 && $r <= 0x2FEF)
            || ($r >= 0x3001 && $r <= 0xD7FF) || ($r >= 0xF900 && $r <= 0xFDCF) || ($r >= 0xFDF0 && $r <= 0xFFFD)
            || ($r >= 0x10000 && $r <= 0xEFFFF);
    }

    private function isNameChar(int $r): bool
    {
        if (!$this->version11) {
            return (XmlCharTable::flags($r) & XmlCharTable::MASK_NAME) !== 0;
        }

        return $this->isNameStart($r) || $r === 0x2D || $r === 0x2E || ($r >= 0x30 && $r <= 0x39) || $r === 0xB7
            || ($r >= 0x300 && $r <= 0x36F) || ($r >= 0x203F && $r <= 0x2040);
    }

    /**
     * 跳过空白，返回跳过的字符数。
     *
     * @phpstan-impure
     */
    private function skipSpace(): int
    {
        $n = 0;
        while ($this->pos < $this->len && self::isSpace($this->r[$this->pos])) {
            $this->pos++;
            $n++;
        }

        return $n;
    }

    private function parseName(): string
    {
        $start = $this->pos;
        if ($this->pos >= $this->len || !$this->isNameStart($this->r[$this->pos])) {
            return '';
        }
        while ($this->pos < $this->len && $this->isNameChar($this->r[$this->pos])) {
            $this->pos++;
        }

        return JavaStrings::fromCodePoints(array_slice($this->r, $start, $this->pos - $start));
    }

    /**
     * 读取带引号的字面量，返回内容（内容里不能有同种引号）；不合法返回 null。
     */
    private function quoted(): ?string
    {
        $q = $this->at(0);
        if ($q !== 0x22 && $q !== 0x27) {
            return null;
        }
        $this->pos++;
        $start = $this->pos;
        while ($this->pos < $this->len) {
            $c = $this->r[$this->pos];
            if ($c === $q) {
                $v = JavaStrings::fromCodePoints(array_slice($this->r, $start, $this->pos - $start));
                $this->pos++;

                return $v;
            }
            if (!self::isXmlChar($c)) {
                return null;
            }
            $this->pos++;
        }

        return null;
    }

    /**
     * 读取 PUBLIC 标识符的第一个字面量：只允许 PubidChar（XMLChar 的 MASK_PUBID）。
     */
    private function quotedPubid(): bool
    {
        $q = $this->at(0);
        if ($q !== 0x22 && $q !== 0x27) {
            return false;
        }
        $this->pos++;
        while ($this->pos < $this->len) {
            $c = $this->r[$this->pos];
            if ($c === $q) {
                $this->pos++;

                return true;
            }
            if ((XmlCharTable::flags($c) & XmlCharTable::MASK_PUBID) === 0) {
                return false;
            }
            $this->pos++;
        }

        return false;
    }

    private function expect(int $c): bool
    {
        if ($this->at(0) === $c) {
            $this->pos++;

            return true;
        }

        return false;
    }

    /**
     * @return array{0: string, 1: string}
     */
    private function parseDocument(): array
    {
        if ($this->hasPrefix('<?xml') && self::isSpace($this->at(5))) {
            $this->parseXmlDecl();
        }
        while (true) {
            $this->skipSpace();
            if ($this->pos >= $this->len) {
                throw $this->fail();
            }
            if ($this->hasPrefix('<?')) {
                $this->parsePi();
            } elseif ($this->hasPrefix('<!--')) {
                $this->parseComment();
            } elseif ($this->hasPrefix('<!DOCTYPE') && !$this->hasDoctype) {
                $this->parseDoctype();
            } elseif ($this->at(0) === 0x3C && $this->isNameStart($this->at(1))) {
                return $this->parseStartTag();
            } else {
                throw $this->fail();
            }
        }
    }

    private function parseXmlDecl(): void
    {
        $this->pos += 5;
        $this->skipSpace();
        if (!$this->hasPrefix('version')) {
            throw $this->fatal();
        }
        $this->pos += 7;
        $this->skipSpace();
        if (!$this->expect(0x3D)) {
            throw $this->fatal();
        }
        $this->skipSpace();
        $version = $this->quoted();
        if ($version === null || ($version !== '1.0' && $version !== '1.1')) {
            throw $this->fatal();
        }
        $this->version11 = $version === '1.1';
        $sawSpace = $this->skipSpace() > 0;
        if ($sawSpace && $this->hasPrefix('encoding')) {
            $this->pos += 8;
            $this->skipSpace();
            if (!$this->expect(0x3D)) {
                throw $this->fatal();
            }
            $this->skipSpace();
            $enc = $this->quoted();
            if ($enc === null || $enc === '' || !self::validEncodingName($enc)) {
                throw $this->fatal();
            }
            $this->checkEncoding(strtolower($enc));
            $sawSpace = $this->skipSpace() > 0;
        }
        if ($sawSpace && $this->hasPrefix('standalone')) {
            $this->pos += 10;
            $this->skipSpace();
            if (!$this->expect(0x3D)) {
                throw $this->fatal();
            }
            $this->skipSpace();
            $v = $this->quoted();
            if ($v === null || ($v !== 'yes' && $v !== 'no')) {
                throw $this->fatal();
            }
            $this->standalone = $v === 'yes';
            $this->skipSpace();
        }
        if (!$this->hasPrefix('?>')) {
            throw $this->fatal();
        }
        $this->pos += 2;
    }

    private static function validEncodingName(string $enc): bool
    {
        return preg_match('/\A[A-Za-z][A-Za-z0-9._-]*\z/', $enc) === 1;
    }

    /**
     * 校验 encoding 声明与实际探测到的字节序是否相容。
     */
    private function checkEncoding(string $enc): void
    {
        switch ($this->kind) {
            case XmlRootExtractor::UTF16LE:
            case XmlRootExtractor::UTF16BE:
                if (in_array($enc, ['utf-16', 'utf-16le', 'utf-16be', 'iso-10646-ucs-2', 'ucs-2'], true)) {
                    return;
                }
                throw $this->fatal();
            case XmlRootExtractor::LATIN1:
                return;
        }
        if ($enc === 'utf-8' || $enc === 'utf8') {
            return;
        }
        throw $this->fatal();
    }

    private function parsePi(): void
    {
        $this->pos += 2;
        $target = $this->parseName();
        if ($target === '' || strcasecmp($target, 'xml') === 0) {
            throw $this->fatal();
        }
        if ($this->hasPrefix('?>')) {
            $this->pos += 2;

            return;
        }
        if ($this->skipSpace() === 0) {
            throw $this->fatal();
        }
        while ($this->pos < $this->len) {
            if ($this->hasPrefix('?>')) {
                $this->pos += 2;

                return;
            }
            if (!self::isXmlChar($this->r[$this->pos])) {
                throw $this->fatal();
            }
            $this->pos++;
        }

        throw $this->fail();
    }

    private function parseComment(): void
    {
        $this->pos += 4;
        while ($this->pos < $this->len) {
            $c = $this->r[$this->pos];
            if ($c === 0x2D && $this->at(1) === 0x2D) {
                if ($this->at(2) === 0x3E) {
                    $this->pos += 3;

                    return;
                }
                throw $this->fatal();
            }
            if (!self::isXmlChar($c)) {
                throw $this->fatal();
            }
            $this->pos++;
        }

        throw $this->fail();
    }

    private function parseDoctype(): void
    {
        $this->pos += 9;
        if ($this->skipSpace() === 0 || $this->parseName() === '') {
            throw $this->fatal();
        }
        $this->hasDoctype = true;
        $this->skipSpace();
        if ($this->hasPrefix('SYSTEM')) {
            $this->externalDtd = true;
            $this->pos += 6;
            if ($this->skipSpace() === 0 || $this->quoted() === null) {
                throw $this->fatal();
            }
        } elseif ($this->hasPrefix('PUBLIC')) {
            $this->externalDtd = true;
            $this->pos += 6;
            if ($this->skipSpace() === 0) {
                throw $this->fatal();
            }
            if (!$this->quotedPubid()) {
                throw $this->fatal();
            }
            if ($this->skipSpace() === 0) {
                throw $this->fatal();
            }
            if ($this->quoted() === null) {
                throw $this->fatal();
            }
        }
        $this->skipSpace();
        if ($this->at(0) === 0x5B) {
            $this->pos++;
            $this->skipInternalSubset();
            $this->skipSpace();
        }
        if (!$this->expect(0x3E)) {
            throw $this->fail();
        }
    }

    /**
     * 解析 DOCTYPE 的内部子集：只接受空白、参数实体引用、注释、处理指令和四种标记声明，
     * 其它内容（例如游离的引号）是致命错误；同时记录声明过的通用实体名，供属性值里的 `&name;` 校验。
     */
    private function skipInternalSubset(): void
    {
        while ($this->pos < $this->len) {
            $this->skipSpace();
            if ($this->at(0) === 0x5D) {
                $this->pos++;

                return;
            }
            if ($this->at(0) === 0x25) {
                $this->pos++;
                $name = $this->parseName();
                if ($name === '' || !$this->expect(0x3B)) {
                    throw $this->fatal();
                }
                // 参数实体的替换文本必须本身是合法的标记声明（这里只认空串或以 `<` 开头），否则是致命错误
                if (!isset($this->peValues[$name])) {
                    throw $this->fatal();
                }
                $trimmed = JavaStrings::trimSpace($this->peValues[$name]);
                if ($trimmed !== '' && !str_starts_with($trimmed, '<')) {
                    throw $this->fatal();
                }
            } elseif ($this->hasPrefix('<!--')) {
                $this->parseComment();
            } elseif ($this->hasPrefix('<?')) {
                $this->parsePi();
            } elseif ($this->hasPrefix('<!ENTITY')) {
                $this->parseEntityDecl();
            } elseif ($this->hasPrefix('<!ELEMENT') || $this->hasPrefix('<!ATTLIST') || $this->hasPrefix('<!NOTATION')) {
                $this->pos += 2;
                $this->skipDeclaration();
            } else {
                throw $this->fail();
            }
        }

        throw $this->fail();
    }

    /**
     * 解析 `<!ENTITY ...>`，记录实体名与是否可以出现在属性值里。
     */
    private function parseEntityDecl(): void
    {
        $this->pos += 8;
        if ($this->skipSpace() === 0) {
            throw $this->fatal();
        }
        $parameter = $this->expect(0x25);
        if ($parameter && $this->skipSpace() === 0) {
            throw $this->fatal();
        }
        $name = $this->parseName();
        if ($name === '' || $this->skipSpace() === 0) {
            throw $this->fatal();
        }
        $value = '';
        $external = true;
        $c = $this->at(0);
        if ($c === 0x22 || $c === 0x27) {
            $v = $this->quoted();
            if ($v === null) {
                throw $this->fatal();
            }
            $value = $v;
            $external = false;
        }
        if ($parameter) {
            $this->peValues[$name] = $value;
        } elseif (!array_key_exists($name, $this->entities)) {
            $this->entities[$name] = !$external && !str_contains($value, '<');
        }
        $this->skipDeclaration();
    }

    /**
     * 跳到标记声明结尾的 `>`，引号里的 `>` 不算。
     */
    private function skipDeclaration(): void
    {
        while ($this->pos < $this->len) {
            $c = $this->r[$this->pos];
            if ($c === 0x3E) {
                $this->pos++;

                return;
            }
            if ($c === 0x22 || $c === 0x27) {
                $this->pos++;
                while ($this->pos < $this->len && $this->r[$this->pos] !== $c) {
                    $this->pos++;
                }
                if ($this->pos >= $this->len) {
                    throw $this->fail();
                }
                $this->pos++;
            } else {
                if (!self::isXmlChar($c)) {
                    throw $this->fatal();
                }
                $this->pos++;
            }
        }

        throw $this->fail();
    }

    /**
     * @return array{0: string, 1: string}
     */
    private function parseStartTag(): array
    {
        $this->pos++; // <
        $qname = $this->parseName();
        /** @var list<array{0: string, 1: string, 2: string}> $attrs [前缀, 本地名, 值] */
        $attrs = [];
        $seen = [];
        while (true) {
            $hadSpace = $this->skipSpace() > 0;
            if ($this->pos >= $this->len) {
                throw $this->fail();
            }
            if ($this->at(0) === 0x3E) {
                $this->pos++;
                break;
            }
            if ($this->at(0) === 0x2F && $this->at(1) === 0x3E) {
                $this->pos += 2;
                break;
            }
            if (!$hadSpace) {
                throw $this->fatal();
            }
            $an = $this->parseName();
            if ($an === '') {
                throw $this->fatal();
            }
            $this->skipSpace();
            if (!$this->expect(0x3D)) {
                throw $this->fail();
            }
            $this->skipSpace();
            $value = $this->attrValue();
            if (isset($seen[$an])) {
                throw $this->fatal();
            }
            $seen[$an] = true;
            $split = $this->splitQName($an);
            if ($split === null) {
                throw $this->fatal();
            }
            $attrs[] = [$split[0], $split[1], $value];
        }

        $bindings = ['xml' => self::XML_NS];
        $defaultNs = '';
        foreach ($attrs as [$prefix, $local, $value]) {
            if ($prefix === '' && $local === 'xmlns') {
                if ($value === self::XML_NS || $value === self::XMLNS_NS) {
                    throw $this->fatal();
                }
                $defaultNs = $value;
            } elseif ($prefix === 'xmlns') {
                if (
                    $local === 'xmlns' || ($value === '' && !$this->version11) || $value === self::XMLNS_NS
                    || ($local === 'xml') !== ($value === self::XML_NS)
                ) {
                    throw $this->fatal();
                }
                if ($value === '') {
                    // XML 1.1：取消前缀绑定
                    unset($bindings[$local]);
                } else {
                    $bindings[$local] = $value;
                }
            }
        }
        // 带前缀的属性必须绑定；展开后同名的属性视为重复
        $expanded = [];
        foreach ($attrs as [$prefix, $local]) {
            if ($prefix === '') {
                if ($local === 'xmlns') {
                    continue;
                }
                $key = "\0" . $local;
            } elseif ($prefix === 'xmlns') {
                continue;
            } else {
                if (!array_key_exists($prefix, $bindings)) {
                    throw $this->fatal();
                }
                $key = $bindings[$prefix] . "\0" . $local;
            }
            if (isset($expanded[$key])) {
                throw $this->fatal();
            }
            $expanded[$key] = true;
        }
        $split = $this->splitQName($qname);
        if ($split === null) {
            throw $this->fatal();
        }
        [$prefix, $local] = $split;
        if ($prefix === '') {
            return [$defaultNs, $local];
        }
        if (!array_key_exists($prefix, $bindings)) {
            throw $this->fatal();
        }

        return [$bindings[$prefix], $local];
    }

    /**
     * 把 `prefix:local` 拆开；多个冒号、空前缀或空本地名都是命名空间错误（返回 null）。
     *
     * @return array{0: string, 1: string}|null
     */
    private function splitQName(string $q): ?array
    {
        $i = strpos($q, ':');
        if ($i === false) {
            return ['', $q];
        }
        if ($i === 0) {
            // XML 1.0：Xerces 把以冒号开头的名字整体当作无前缀的本地名；XML 1.1 则报错
            return $this->version11 ? null : ['', $q];
        }
        $prefix = substr($q, 0, $i);
        $local = substr($q, $i + 1);
        if ($local === '' || str_contains($local, ':')) {
            return null;
        }

        return [$prefix, $local];
    }

    /**
     * 读取属性值：不允许 `<`，实体引用认预定义的五个、字符引用和内部子集声明过的实体；DOCTYPE 带外部子集时放过未声明的实体。
     */
    private function attrValue(): string
    {
        $q = $this->at(0);
        if ($q !== 0x22 && $q !== 0x27) {
            throw $this->fail();
        }
        $this->pos++;
        $b = '';
        while ($this->pos < $this->len) {
            $c = $this->r[$this->pos];
            if ($c === $q) {
                $this->pos++;

                return $b;
            }
            if ($c === 0x3C) {
                throw $this->fatal();
            }
            if ($c === 0x26) {
                $b .= $this->reference();
            } else {
                if (!self::isXmlChar($c)) {
                    throw $this->fatal();
                }
                $b .= JavaStrings::chr($c);
                $this->pos++;
            }
        }

        throw $this->fail();
    }

    private function reference(): string
    {
        $this->pos++; // &
        if ($this->at(0) === 0x23) {
            $this->pos++;
            $base = 10;
            if ($this->at(0) === 0x78) {
                $base = 16;
                $this->pos++;
            }
            $v = 0;
            $digits = 0;
            while ($this->pos < $this->len) {
                $c = $this->r[$this->pos];
                if ($c >= 0x30 && $c <= 0x39) {
                    $d = $c - 0x30;
                } elseif ($base === 16 && $c >= 0x61 && $c <= 0x66) {
                    $d = $c - 0x61 + 10;
                } elseif ($base === 16 && $c >= 0x41 && $c <= 0x46) {
                    $d = $c - 0x41 + 10;
                } else {
                    break;
                }
                $v = $v * $base + $d;
                $digits++;
                $this->pos++;
                if ($v > 0x10FFFF) {
                    throw $this->fatal();
                }
            }
            if ($digits === 0 || !$this->expect(0x3B) || !self::isXmlChar($v)) {
                throw $this->fatal();
            }

            return JavaStrings::chr($v);
        }
        $name = $this->parseName();
        if ($name === '' || !$this->expect(0x3B)) {
            throw $this->fatal();
        }
        switch ($name) {
            case 'lt':
                return '<';
            case 'gt':
                return '>';
            case 'amp':
                return '&';
            case 'quot':
                return '"';
            case 'apos':
                return "'";
        }
        if (array_key_exists($name, $this->entities)) {
            if (!$this->entities[$name]) {
                throw $this->fatal();
            }

            return '';
        }
        if ($this->externalDtd && !$this->standalone) {
            return '';
        }

        throw $this->fatal();
    }
}
