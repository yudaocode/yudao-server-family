<?php

declare(strict_types=1);

namespace app\system\mail\jsoup;

/**
 * 对应 MailTemplateServiceImpl#formatMailTemplateContent 在参数替换之后的 Jsoup 处理：
 * 整篇文档按 Jsoup.parse、片段按 Jsoup.parseBodyFragment 解析，prettyPrint(false) 输出，<pre> 改写为 <div>。
 *
 * 照 Go 版 go/internal/system/mail/jsoup.go 逐段移植（后者移植 Jsoup 1.24.1 的 Tokeniser、HtmlTreeBuilder、
 * HtmlTreeBuilderState 与 Printer），不依赖任何 HTML 解析库；命名实体表见 EntityTable（与 Jsoup 的 2125 个带分号实体名一致）。
 * 期望值来自 Jsoup 1.24.1 的实测输出，差分测试见 tests/Unit/system/mail/JsoupTest.php（8743 条，同 Go testdata）。
 * 移植自 Jsoup 1.24.1：Copyright (c) 2009-2026 Jonathan Hedley <https://jsoup.org/>，MIT 许可，全文见同目录 NOTICE。
 *
 * 已知差异（同 Go）：输入需为合法 UTF-8（Java 侧字符串来自 JSON 解码，不会有非法字节）；分词时非法字节按 Go 的
 * []rune 转换成 U+FFFD。
 *
 * @phpstan-import-type Attr from Node
 */
final class Jsoup
{
    /** 对应 Java PATTERN_HTML_DOCUMENT：CASE_INSENSITIVE 只折叠 ASCII，\s 为 [ \t\n\x0B\f\r]。 */
    private const DOCUMENT_PATTERN = '/<(?:!doctype|html|head|body)[ \t\n\x0B\f\r\/>]/i';

    /** 对应 Attribute.booleanAttributes。 */
    private const BOOLEAN_ATTRS = ['allowfullscreen' => true, 'async' => true, 'autofocus' => true, 'checked' => true,
        'compact' => true, 'declare' => true, 'default' => true, 'defer' => true, 'disabled' => true,
        'formnovalidate' => true, 'hidden' => true, 'inert' => true, 'ismap' => true, 'itemscope' => true,
        'multiple' => true, 'muted' => true, 'nohref' => true, 'noresize' => true, 'noshade' => true,
        'novalidate' => true, 'nowrap' => true, 'open' => true, 'readonly' => true, 'required' => true,
        'reversed' => true, 'seamless' => true, 'selected' => true, 'sortable' => true, 'truespeed' => true,
        'typemustmatch' => true];

    /** 对应 Jsoup 的 base 转义集（也是不带分号也能识别的 106 个传统实体）。 */
    public const BASE_ENTITIES = ['AElig' => true, 'AMP' => true, 'Aacute' => true, 'Acirc' => true, 'Agrave' => true,
        'Aring' => true, 'Atilde' => true, 'Auml' => true, 'COPY' => true, 'Ccedil' => true, 'ETH' => true,
        'Eacute' => true, 'Ecirc' => true, 'Egrave' => true, 'Euml' => true, 'GT' => true, 'Iacute' => true,
        'Icirc' => true, 'Igrave' => true, 'Iuml' => true, 'LT' => true, 'Ntilde' => true, 'Oacute' => true,
        'Ocirc' => true, 'Ograve' => true, 'Oslash' => true, 'Otilde' => true, 'Ouml' => true, 'QUOT' => true,
        'REG' => true, 'THORN' => true, 'Uacute' => true, 'Ucirc' => true, 'Ugrave' => true, 'Uuml' => true,
        'Yacute' => true, 'aacute' => true, 'acirc' => true, 'acute' => true, 'aelig' => true, 'agrave' => true,
        'amp' => true, 'aring' => true, 'atilde' => true, 'auml' => true, 'brvbar' => true, 'ccedil' => true,
        'cedil' => true, 'cent' => true, 'copy' => true, 'curren' => true, 'deg' => true, 'divide' => true,
        'eacute' => true, 'ecirc' => true, 'egrave' => true, 'eth' => true, 'euml' => true, 'frac12' => true,
        'frac14' => true, 'frac34' => true, 'gt' => true, 'iacute' => true, 'icirc' => true, 'iexcl' => true,
        'igrave' => true, 'iquest' => true, 'iuml' => true, 'laquo' => true, 'lt' => true, 'macr' => true,
        'micro' => true, 'middot' => true, 'nbsp' => true, 'not' => true, 'ntilde' => true, 'oacute' => true,
        'ocirc' => true, 'ograve' => true, 'ordf' => true, 'ordm' => true, 'oslash' => true, 'otilde' => true,
        'ouml' => true, 'para' => true, 'plusmn' => true, 'pound' => true, 'quot' => true, 'raquo' => true,
        'reg' => true, 'sect' => true, 'shy' => true, 'sup1' => true, 'sup2' => true, 'sup3' => true, 'szlig' => true,
        'thorn' => true, 'times' => true, 'uacute' => true, 'ucirc' => true, 'ugrave' => true, 'uml' => true,
        'uuml' => true, 'yacute' => true, 'yen' => true, 'yuml' => true];

    /** WTF-8 编码的代理项（高代理项后紧跟低代理项时成对匹配） */
    private const SURROGATE_PATTERN = '/(\xED[\xA0-\xAF][\x80-\xBF]\xED[\xB0-\xBF][\x80-\xBF]|\xED[\xA0-\xBF][\x80-\xBF])/';

    /** @var array<string, string>|null */
    private static ?array $textEscapes = null;
    /** @var array<string, string>|null */
    private static ?array $attrEscapes = null;

    /**
     * 对应 Go FormatHTML：空串原样返回；命中 PATTERN_HTML_DOCUMENT 时整篇解析并输出整篇，否则按 body 片段解析并只输出
     * body 的内部 HTML。所有 <pre> 改为不带属性的 <div>，<pre> 内恰好只有一个 <code> 子元素时同时清除 <code> 的属性。
     */
    public static function formatHtml(string $content): string
    {
        if ($content === '') {
            return $content;
        }
        $tb = new TreeBuilder($content);
        if (preg_match(self::DOCUMENT_PATTERN, $content) === 1) {
            $root = $tb->parseDocument();
        } else {
            $root = $tb->parseBodyFragment();
        }
        self::rewritePre($root);
        $out = '';
        foreach ($root->children as $c) {
            self::printNode($out, $c, $tb->seen);
        }
        return $out;
    }

    /** 按文档顺序处理 document.select("pre")：先收集再改写，与 Jsoup 的 Elements 快照一致。 */
    private static function rewritePre(Node $root): void
    {
        $pres = [];
        $walk = static function (Node $n) use (&$walk, &$pres): void {
            foreach ($n->children as $c) {
                if ($c->kind === Node::ELEMENT) {
                    if ($c->norm === 'pre') {
                        $pres[] = $c;
                    }
                    $walk($c);
                }
            }
        };
        $walk($root);
        foreach ($pres as $pre) {
            if (\count($pre->children) === 1 && $pre->children[0]->kind === Node::ELEMENT && $pre->children[0]->norm === 'code') {
                $pre->children[0]->attrs = [];
            }
            $pre->name = 'div';
            $pre->norm = 'div';
            $pre->attrs = [];
        }
    }

    // ========== 输出（Printer，prettyPrint=false，HTML 语法，base 转义，UTF-8） ==========

    /**
     * @param array<string, bool> $seen 解析中见过自闭合写法的外来标签（Jsoup 的 Tag 在一次解析内共享）
     */
    private static function printNode(string &$sb, Node $n, array $seen): void
    {
        switch ($n->kind) {
            case Node::TEXT:
                $sb .= self::escape($n->data, false);
                break;
            case Node::DATA:
                $sb .= $n->data;
                break;
            case Node::CDATA:
                $sb .= '<![CDATA[' . $n->data . ']]>';
                break;
            case Node::COMMENT:
                $sb .= '<!--' . $n->data . '-->';
                break;
            case Node::PI:
                $sb .= '<?' . $n->target . ' ' . $n->data . '?>';
                break;
            case Node::DOCTYPE:
                self::printDoctype($sb, $n);
                break;
            case Node::ELEMENT:
                self::printElement($sb, $n, $seen);
                break;
        }
    }

    /** 对应 DocumentType#outerHtmlHead：没有 PUBLIC/SYSTEM 标识时写小写 <!doctype。 */
    private static function printDoctype(string &$sb, Node $n): void
    {
        $sb .= self::isBlank($n->publicId) && self::isBlank($n->systemId) ? '<!doctype' : '<!DOCTYPE';
        if (!self::isBlank($n->dtName)) {
            $sb .= ' ' . $n->dtName;
        }
        if (!self::isBlank($n->pubSys)) {
            $sb .= ' ' . $n->pubSys;
        }
        if (!self::isBlank($n->publicId)) {
            $sb .= ' "' . $n->publicId . '"';
        }
        if (!self::isBlank($n->systemId)) {
            $q = str_contains($n->systemId, '"') ? "'" : '"';
            $sb .= ' ' . $q . $n->systemId . $q;
        }
        $sb .= '>';
    }

    /**
     * @param array<string, bool> $seen
     */
    private static function printElement(string &$sb, Node $n, array $seen): void
    {
        $sb .= '<' . $n->name;
        if ($n->attrs !== []) {
            self::printAttributes($sb, $n->attrs);
        }
        $void = $n->ns === Node::NS_HTML && isset(Tags::VOID[$n->norm]);
        if ($n->children === [] || $void) {
            if ($n->ns !== Node::NS_HTML && isset($seen[$n->ns . ':' . $n->name])) {
                $sb .= ' />';
            } elseif ($void) {
                $sb .= '>';
            } else {
                $sb .= '></' . $n->name . '>';
            }
            return;
        }
        $sb .= '>';
        // pre、listing、textarea 的首个换行会被解析器吞掉，保留下来的开头换行补一个
        if ($n->ns === Node::NS_HTML && ($n->norm === 'pre' || $n->norm === 'listing' || $n->norm === 'textarea')) {
            $f = $n->children[0];
            if (($f->kind === Node::TEXT || $f->kind === Node::CDATA) && ($f->data !== '' && ($f->data[0] === "\n" || $f->data[0] === "\r"))) {
                $sb .= "\n";
            }
        }
        foreach ($n->children as $c) {
            self::printNode($sb, $c, $seen);
        }
        $sb .= '</' . $n->name . '>';
    }

    /**
     * 对应 Attributes#html：非法属性名按 [\x00-\x1f\x7f-\x9f "'/=]+ 替换成 _，替换后与已有名字（忽略大小写）重名时前面再补 _。
     *
     * @param list<Attr> $attrs
     */
    private static function printAttributes(string &$sb, array $attrs): void
    {
        $used = null;
        foreach ($attrs as $a) {
            $key = $a['k'];
            $valid = self::validKey($key);
            if ($valid !== $key) {
                if ($used === null) {
                    $used = [];
                    foreach ($attrs as $b) {
                        $used[strtolower($b['k'])] = true;
                    }
                }
                while (isset($used[strtolower($valid)])) {
                    $valid = '_' . $valid;
                }
                $used[strtolower($valid)] = true;
            }
            $sb .= ' ' . $valid;
            $collapse = !$a['h'] || (($a['v'] === '' || self::equalFold($a['v'], $valid)) && isset(self::BOOLEAN_ATTRS[strtolower($valid)]));
            if (!$collapse) {
                $sb .= '="' . self::escape($a['v'], true) . '"';
            }
        }
    }

    /** 对应 Attribute.getValidKey(key, html)。属性名来自分词器，总是合法 UTF-8。 */
    private static function validKey(string $key): string
    {
        if ($key === '') {
            return '_';
        }
        $out = preg_replace('/[\x{00}-\x{1f}\x{7f}-\x{9f} "\'\/=]+/u', '_', $key);
        return $out ?? $key;
    }

    /**
     * 对应 Entities.escape（base 模式、UTF-8）：& < > 与 U+00A0 转义；属性里还转义 "；小于 0x20（制表、换行、回车除外）
     * 与孤立代理项写成 &#x..;。其它非法字节原样输出（同 Go）。
     */
    public static function escape(string $s, bool $inAttr): string
    {
        $map = $inAttr ? (self::$attrEscapes ??= self::escapeMap(true)) : (self::$textEscapes ??= self::escapeMap(false));
        if (!str_contains($s, "\xED")) {
            return strtr($s, $map);
        }
        $parts = preg_split(self::SURROGATE_PATTERN, $s, -1, PREG_SPLIT_DELIM_CAPTURE);
        if ($parts === false) {
            return strtr($s, $map);
        }
        $out = '';
        foreach ($parts as $i => $part) {
            if ($i % 2 === 0) {
                $out .= strtr($part, $map);
                continue;
            }
            $cp = self::surrogateAt($part, 0);
            if (\strlen($part) === 6) {
                $lo = self::surrogateAt($part, 3);
                $out .= (string) mb_chr(0x10000 + (($cp - 0xD800) << 10) + ($lo - 0xDC00), 'UTF-8');
            } else {
                $out .= '&#x' . dechex($cp) . ';';
            }
        }
        return $out;
    }

    /**
     * @return array<string, string>
     */
    private static function escapeMap(bool $inAttr): array
    {
        $map = ['&' => '&amp;', '<' => '&lt;', '>' => '&gt;', "\u{A0}" => '&nbsp;'];
        if ($inAttr) {
            $map['"'] = '&quot;';
        }
        for ($c = 0; $c < 0x20; $c++) {
            if ($c !== 0x09 && $c !== 0x0A && $c !== 0x0D) {
                $map[\chr($c)] = '&#x' . dechex($c) . ';';
            }
        }
        return $map;
    }

    private static function surrogateAt(string $s, int $i): int
    {
        return 0xD000 + ((\ord($s[$i + 1]) & 0x3F) << 6) + (\ord($s[$i + 2]) & 0x3F);
    }

    /** 把码点转成字符串；代理项码点按 WTF-8 保存，输出时再还原成 &#x..;。 */
    public static function codePointString(int $cp): string
    {
        if ($cp < 0x80) {
            return \chr($cp);
        }
        if ($cp >= 0xD800 && $cp <= 0xDFFF) {
            return "\xED" . \chr(0x80 | (($cp >> 6) & 0x3F)) . \chr(0x80 | ($cp & 0x3F));
        }
        $s = mb_chr($cp, 'UTF-8');
        return $s === false ? "\u{FFFD}" : $s;
    }

    /** 对应 Entities.codepointsForName：带分号的 HTML5 命名实体。 */
    public static function entityCodepoints(string $name): ?string
    {
        return EntityTable::MAP[$name] ?? null;
    }

    /** 对应 Entities.findPrefix：输入的最长 base 实体名前缀。 */
    public static function findBasePrefix(string $input): string
    {
        for ($n = \strlen($input); $n > 0; $n--) {
            $p = substr($input, 0, $n);
            if (isset(self::BASE_ENTITIES[$p])) {
                return $p;
            }
        }
        return '';
    }

    public static function equalFold(string $a, string $b): bool
    {
        return \strlen($a) === \strlen($b) && strcasecmp($a, $b) === 0;
    }

    public static function isWs(int $c): bool
    {
        return $c === 0x20 || $c === 0x09 || $c === 0x0A || $c === 0x0C || $c === 0x0D;
    }

    /** 对应 StringUtil.isBlank：空串或只含 HTML 空白。 */
    public static function isBlank(string $s): bool
    {
        return strspn($s, " \t\n\f\r") === \strlen($s);
    }
}
