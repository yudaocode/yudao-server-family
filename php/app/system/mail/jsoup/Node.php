<?php

declare(strict_types=1);

namespace app\system\mail\jsoup;

/**
 * 解析树的节点（对应 Go jpNode）。属性的 h 为 false 对应 Jsoup 的 null 值（`<p foo>` 的 foo），输出时折叠成不带等号的形式。
 *
 * @phpstan-type Attr array{k: string, v: string, h: bool}
 */
final class Node
{
    public const DOCUMENT = 0;
    public const ELEMENT = 1;
    public const TEXT = 2;
    /** script、style 等的原始文本，输出不转义 */
    public const DATA = 3;
    /** <![CDATA[...]]>（仅外来内容里出现） */
    public const CDATA = 4;
    public const COMMENT = 5;
    /** 处理指令 <?target data?> */
    public const PI = 6;
    public const DOCTYPE = 7;

    public const NS_HTML = 'html';
    public const NS_SVG = 'svg';
    public const NS_MATH = 'math';

    public ?Node $parent = null;
    /** @var list<Node> */
    public array $children = [];

    /** 元素：name 为输出的标签名，norm 为小写名，ns 为命名空间 */
    public string $name = '';
    public string $norm = '';
    public string $ns = '';
    /** @var list<Attr> */
    public array $attrs = [];

    /** 文本、注释、数据、处理指令的内容 */
    public string $data = '';
    /** 处理指令的 target */
    public string $target = '';

    public string $dtName = '';
    /** "PUBLIC"/"SYSTEM"（未出现时为空） */
    public string $pubSys = '';
    public string $publicId = '';
    public string $systemId = '';

    /** 仅 Document：怪异模式 */
    public bool $quirks = false;

    public function __construct(public int $kind) {}

    public static function element(string $name, string $norm, string $ns): self
    {
        $n = new self(self::ELEMENT);
        $n->name = $name;
        $n->norm = $norm;
        $n->ns = $ns;
        return $n;
    }

    public static function withData(int $kind, string $data): self
    {
        $n = new self($kind);
        $n->data = $data;
        return $n;
    }

    public function indexOf(Node $c): int
    {
        for ($i = \count($this->children) - 1; $i >= 0; $i--) {
            if ($this->children[$i] === $c) {
                return $i;
            }
        }
        return -1;
    }

    /** 对应 Node.remove()。 */
    public function detach(): void
    {
        $p = $this->parent;
        if ($p === null) {
            return;
        }
        $i = $p->indexOf($this);
        if ($i >= 0) {
            array_splice($p->children, $i, 1);
        }
        $this->parent = null;
    }

    /** 对应 Element.appendChild：先从原父节点摘下。 */
    public function appendChild(Node $c): void
    {
        $c->detach();
        $c->parent = $this;
        $this->children[] = $c;
    }

    /**
     * 对应 Element.appendChildren(list)：先复制列表，再逐个移动。
     *
     * @param list<Node> $list
     */
    public function appendChildren(array $list): void
    {
        foreach ($list as $c) {
            $this->appendChild($c);
        }
    }

    /** 对应 Node.before(node)：node 插到本节点之前（node 已先摘下）。 */
    public function before(Node $c): void
    {
        $p = $this->parent;
        if ($p === null) {
            return;
        }
        $c->detach();
        $i = $p->indexOf($this);
        $c->parent = $p;
        array_splice($p->children, $i, 0, [$c]);
    }

    public function hasAttr(string $key): bool
    {
        foreach ($this->attrs as $a) {
            if ($a['k'] === $key) {
                return true;
            }
        }
        return false;
    }

    /** 对应 Element.attr(key)：按 ASCII 忽略大小写取值，缺失或 null 时为空串。 */
    public function attrOf(string $key): string
    {
        foreach ($this->attrs as $a) {
            if (Jsoup::equalFold($a['k'], $key)) {
                return $a['v'];
            }
        }
        return '';
    }

    public function opts(): int
    {
        return Tags::options($this->norm, $this->ns);
    }

    public function isHtml(): bool
    {
        return $this->ns === self::NS_HTML;
    }

    public function isHtmlNamed(string $name): bool
    {
        return $this->ns === self::NS_HTML && $this->norm === $name;
    }

    /** 对应 tag.is(Tag.Data)：HTML 的 iframe、noembed、noframes、script、style、xmp 与 SVG 的 script。 */
    public function isDataTag(): bool
    {
        return match ($this->ns) {
            self::NS_HTML => isset(Tags::DATA[$this->norm]),
            self::NS_SVG => $this->norm === 'script',
            default => false,
        };
    }
}
