<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * Tika 的 MimeTypesReader：把 tika-mimetypes.xml 读入 MimeTypes。
 * Java 用非命名空间感知的 SAX 解析，按 qName 处理 mime-type、alias、sub-class-of、glob、root-XML、magic、match 等元素；
 * 这里用 XMLReader 按同样的顺序处理，嵌套的 `<match>` 用 ClauseRecord 栈还原为 AndClause、OrClause、MinShouldMatchClause。
 */
final class MimeTypesReader
{
    private ?MimeType $typ = null;

    private int $priority = 0;

    private ?ClauseRecord $current = null;

    private function __construct(private readonly MimeTypes $types) {}

    public static function read(string $xml, MimeTypes $types): void
    {
        (new self($types))->parse($xml);
    }

    private function parse(string $xml): void
    {
        $previous = libxml_use_internal_errors(true);
        libxml_clear_errors();
        $reader = new \XMLReader();
        try {
            if (!$reader->XML($xml, null, LIBXML_NONET | LIBXML_COMPACT)) {
                throw new \RuntimeException('filetype: 无法解析 tika-mimetypes.xml');
            }
            while ($reader->read()) {
                if ($reader->nodeType === \XMLReader::ELEMENT) {
                    $attrs = [];
                    $empty = $reader->isEmptyElement;
                    $name = $reader->name;
                    if ($reader->hasAttributes && $reader->moveToFirstAttribute()) {
                        do {
                            $attrs[$reader->name] = $reader->value;
                        } while ($reader->moveToNextAttribute());
                        $reader->moveToElement();
                    }
                    $this->startElement($name, $attrs);
                    if ($empty) {
                        $this->endElement($name);
                    }
                } elseif ($reader->nodeType === \XMLReader::END_ELEMENT) {
                    $this->endElement($reader->name);
                }
            }
            $errors = libxml_get_errors();
            if ($errors !== []) {
                throw new \RuntimeException('filetype: tika-mimetypes.xml 格式错误：' . trim($errors[0]->message));
            }
        } finally {
            $reader->close();
            libxml_clear_errors();
            libxml_use_internal_errors($previous);
        }
    }

    /**
     * ClauseRecord.stop：有子条件的 match 与子条件组成 And；子条件有多个时先组成 Or。
     */
    private function stop(ClauseRecord $rec): void
    {
        $clause = $rec->clause;
        if ($clause instanceof MinShouldMatchVal) {
            $count = count($rec->subclauses);
            if ($count === 0) {
                throw new \RuntimeException('filetype: clauses must be not null with size > 0');
            }
            if ($clause->val > $count) {
                throw new \RuntimeException(sprintf('filetype: min (%d) cannot be > clauses.size (%d)', $clause->val, $count));
            }
            if ($clause->val <= 0) {
                throw new \RuntimeException('filetype: min cannot be <= 0: ' . $clause->val);
            }
            $clause = new MinShouldMatchClause($clause->val, $rec->subclauses);
        } elseif ($rec->subclauses !== [] && $clause !== null) {
            $sub = count($rec->subclauses) === 1 ? $rec->subclauses[0] : new OrClause($rec->subclauses);
            $clause = new AndClause([$clause, $sub]);
        }
        $rec->clause = $clause;
        if ($rec->parent === null || $clause === null) {
            throw new \RuntimeException('filetype: match 不在 magic 内');
        }
        $rec->parent->subclauses[] = $clause;
        $this->current = $rec->parent;
    }

    /**
     * @param array<string, string> $attrs
     */
    private function startElement(string $name, array $attrs): void
    {
        $typ = $this->typ;
        if ($typ === null) {
            if ($name === 'mime-type') {
                $typeName = $attrs['type'] ?? null;
                $interpreted = ($attrs['interpreted'] ?? null) === 'true';
                if ($typeName === null) {
                    throw new \RuntimeException('filetype: mime-type 缺少 type 属性');
                }
                $t = $this->types->forNameRegister($typeName);
                $this->typ = $t;
                $t->interpreted = $interpreted;
            }

            return;
        }
        switch ($name) {
            case 'alias':
                $v = $attrs['type'] ?? throw new \RuntimeException('filetype: alias 缺少 type 属性');
                $alias = MediaType::parse($v) ?? throw new \RuntimeException('filetype: alias 非法: ' . $v);
                $this->types->registry()->addAlias($typ->typ, $alias);
                break;
            case 'sub-class-of':
                $v = $attrs['type'] ?? throw new \RuntimeException('filetype: sub-class-of 缺少 type 属性');
                $parent = MediaType::parse($v) ?? throw new \RuntimeException('filetype: sub-class-of 非法: ' . $v);
                $this->types->registry()->addSuperType($typ->typ, $parent);
                break;
            case 'glob':
                if (isset($attrs['pattern'])) {
                    $isRegex = isset($attrs['isregex']) && strcasecmp($attrs['isregex'], 'true') === 0;
                    $this->types->patterns()->add($attrs['pattern'], $isRegex, $typ);
                }
                break;
            case 'root-XML':
                $typ->addRootXml($attrs['namespaceURI'] ?? '', $attrs['localName'] ?? '');
                break;
            case 'match':
                if (isset($attrs['minShouldMatch'])) {
                    $n = JavaStrings::parseInt($attrs['minShouldMatch'], 10, 32)
                        ?? throw new \RuntimeException('filetype: minShouldMatch 非法: ' . $attrs['minShouldMatch']);
                    $this->current = new ClauseRecord($this->current, new MinShouldMatchVal($n));

                    return;
                }
                $kind = $attrs['type'] ?? 'string';
                $offset = $attrs['offset'] ?? null;
                $value = $attrs['value'] ?? null;
                $mask = $attrs['mask'] ?? null;
                $det = MagicParser::parse($kind, $offset, $value, $mask);
                $this->current = new ClauseRecord($this->current, new MagicMatch($typ->typ, $kind, $offset, $value, $mask, $det));
                break;
            case 'magic':
                $this->priority = 50;
                if (isset($attrs['priority']) && $attrs['priority'] !== '') {
                    $this->priority = JavaStrings::parseInt($attrs['priority'], 10, 32)
                        ?? throw new \RuntimeException('filetype: priority 非法: ' . $attrs['priority']);
                }
                $this->current = new ClauseRecord($this->current, null);
                break;
        }
    }

    private function endElement(string $name): void
    {
        $typ = $this->typ;
        if ($typ === null) {
            return;
        }
        switch ($name) {
            case 'mime-type':
                $this->typ = null;
                break;
            case 'match':
                if ($this->current === null) {
                    throw new \RuntimeException('filetype: match 不在 magic 内');
                }
                $this->stop($this->current);
                break;
            case 'magic':
                if ($this->current !== null) {
                    foreach ($this->current->subclauses as $c) {
                        $typ->addMagic(new Magic($typ, $this->priority, $c));
                    }
                }
                $this->current = null;
                break;
        }
    }
}
