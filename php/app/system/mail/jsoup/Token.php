<?php

declare(strict_types=1);

namespace app\system\mail\jsoup;

/**
 * 解析令牌（对应 Go jpToken）。
 *
 * @phpstan-import-type Attr from Node
 */
final class Token
{
    public const DOCTYPE = 0;
    public const START = 1;
    public const END = 2;
    public const COMMENT = 3;
    public const CHAR = 4;
    public const EOF = 5;

    public const MAX_ATTRIBUTES = 512;

    /** 标签名（保留输入大小写） */
    public Buf $name;
    /** 小写标签名 */
    public string $norm = '';
    public bool $selfClosing = false;
    /** @var list<Attr> */
    public array $attrs = [];
    /** 对应 Java attributes != null */
    public bool $attrList = false;
    public Buf $attrName;
    public Buf $attrValue;
    public bool $emptyAttrV = false;

    /** 字符、注释（含处理指令） */
    public Buf $data;
    public bool $hasNull = false;
    public bool $isCData = false;
    public bool $bogus = false;
    public bool $isPI = false;
    public Buf $target;

    public Buf $dtName;
    public string $pubSys = '';
    public Buf $pubId;
    public Buf $sysId;
    public bool $forceQuirks = false;

    public function __construct(public int $typ)
    {
        $this->name = new Buf();
        $this->attrName = new Buf();
        $this->attrValue = new Buf();
        $this->data = new Buf();
        $this->target = new Buf();
        $this->dtName = new Buf();
        $this->pubId = new Buf();
        $this->sysId = new Buf();
    }

    public static function start(string $name): self
    {
        return (new self(self::START))->setName($name);
    }

    public static function end(string $name): self
    {
        return (new self(self::END))->setName($name);
    }

    public function setName(string $name): self
    {
        $this->name->set($name);
        $this->norm = strtolower($name);
        return $this;
    }

    public function appendTagName(string $s): void
    {
        $this->name->append(str_replace("\0", "\u{FFFD}", $s));
        $this->norm = strtolower($this->name->buf);
    }

    public function resetPendingAttr(): void
    {
        $this->attrName->reset();
        $this->attrValue->reset();
        $this->emptyAttrV = false;
    }

    /** 对应 Token.Tag#newAttribute：结算上一个待定属性（总数不超过 512，同名属性由建元素时去重）。 */
    public function newAttribute(): void
    {
        $this->attrList = true;
        if ($this->attrName->has && \count($this->attrs) < self::MAX_ATTRIBUTES) {
            $name = $this->attrName->buf;
            if ($name !== '') {
                if ($this->attrValue->has) {
                    $this->attrs[] = ['k' => $name, 'v' => $this->attrValue->buf, 'h' => true];
                } else {
                    $this->attrs[] = ['k' => $name, 'v' => '', 'h' => $this->emptyAttrV];
                }
            }
        }
        $this->resetPendingAttr();
    }

    public function finaliseTag(): void
    {
        if ($this->attrName->has) {
            $this->newAttribute();
        }
    }

    public function hasAttrIgnoreCase(string $key): bool
    {
        foreach ($this->attrs as $a) {
            if (Jsoup::equalFold($a['k'], $key)) {
                return true;
            }
        }
        return false;
    }

    /** 对应 Attributes.get(key)：区分大小写，null 值按空串。 */
    public function attrGet(string $key): string
    {
        foreach ($this->attrs as $a) {
            if ($a['k'] === $key) {
                return $a['v'];
            }
        }
        return '';
    }

    public function normalizeNulls(bool $replace): void
    {
        if (!$this->hasNull) {
            return;
        }
        $this->data->set(str_replace("\0", $replace ? "\u{FFFD}" : '', $this->data->buf));
        $this->hasNull = false;
    }

    public function resetChar(): void
    {
        $this->data->reset();
        $this->hasNull = false;
        $this->isCData = false;
    }

    public function isStartTag(): bool
    {
        return $this->typ === self::START;
    }

    public function isEndTag(): bool
    {
        return $this->typ === self::END;
    }

    public function isCharacter(): bool
    {
        return $this->typ === self::CHAR;
    }

    public function isComment(): bool
    {
        return $this->typ === self::COMMENT;
    }

    public function isDoctype(): bool
    {
        return $this->typ === self::DOCTYPE;
    }

    public function isEof(): bool
    {
        return $this->typ === self::EOF;
    }
}
