<?php

declare(strict_types=1);

namespace app\system\mail\jsoup;

/**
 * 对应 Jsoup HtmlTreeBuilder 与 HtmlTreeBuilderState（Go jpBuilder）。
 */
final class TreeBuilder
{
    private const INITIAL = 0;
    private const BEFORE_HTML = 1;
    private const BEFORE_HEAD = 2;
    private const IN_HEAD = 3;
    private const AFTER_HEAD = 4;
    private const IN_BODY = 5;
    private const TEXT = 6;
    private const IN_TABLE = 7;
    private const IN_TABLE_TEXT = 8;
    private const IN_CAPTION = 9;
    private const IN_COLUMN_GROUP = 10;
    private const IN_TABLE_BODY = 11;
    private const IN_ROW = 12;
    private const IN_CELL = 13;
    private const IN_TEMPLATE = 14;
    private const AFTER_BODY = 15;
    private const IN_FRAMESET = 16;
    private const AFTER_FRAMESET = 17;
    private const AFTER_AFTER_BODY = 18;
    private const AFTER_AFTER_FRAMESET = 19;
    private const FOREIGN = 20;

    /** 含标记 */
    private const MAX_FORMATTING_ELEMENTS = 512;
    private const MAX_USED_FORMATTING_ELEMENTS = 12;
    /** Parser 默认最大嵌套深度 */
    private const MAX_DEPTH = 512;

    private const HEADINGS = ['h1' => true, 'h2' => true, 'h3' => true, 'h4' => true, 'h5' => true, 'h6' => true];

    /** ForeignNames：SVG 标签与属性的大小写还原（小写名 => 原名）。 */
    private const SVG_TAGS = ['altGlyph', 'altGlyphDef', 'altGlyphItem', 'animateColor', 'animateMotion',
        'animateTransform', 'clipPath', 'feBlend', 'feColorMatrix', 'feComponentTransfer',
        'feComposite', 'feConvolveMatrix', 'feDiffuseLighting', 'feDisplacementMap', 'feDistantLight',
        'feDropShadow', 'feFlood', 'feFuncA', 'feFuncB', 'feFuncG', 'feFuncR',
        'feGaussianBlur', 'feImage', 'feMerge', 'feMergeNode', 'feMorphology',
        'feOffset', 'fePointLight', 'feSpecularLighting', 'feSpotLight', 'feTile',
        'feTurbulence', 'foreignObject', 'glyphRef', 'linearGradient', 'radialGradient', 'textPath'];
    private const SVG_ATTRS = ['attributeName', 'attributeType', 'baseFrequency', 'baseProfile', 'calcMode',
        'clipPathUnits', 'diffuseConstant', 'edgeMode', 'filterUnits', 'glyphRef',
        'gradientTransform', 'gradientUnits', 'kernelMatrix', 'kernelUnitLength', 'keyPoints',
        'keySplines', 'keyTimes', 'lengthAdjust', 'limitingConeAngle', 'markerHeight',
        'markerUnits', 'markerWidth', 'maskContentUnits', 'maskUnits', 'numOctaves',
        'pathLength', 'patternContentUnits', 'patternTransform', 'patternUnits', 'pointsAtX',
        'pointsAtY', 'pointsAtZ', 'preserveAlpha', 'preserveAspectRatio', 'primitiveUnits',
        'refX', 'refY', 'repeatCount', 'repeatDur', 'requiredExtensions',
        'requiredFeatures', 'specularConstant', 'specularExponent', 'spreadMethod', 'startOffset',
        'stdDeviation', 'stitchTiles', 'surfaceScale', 'systemLanguage', 'tableValues',
        'targetX', 'targetY', 'textLength', 'viewBox', 'viewTarget',
        'xChannelSelector', 'yChannelSelector', 'zoomAndPan'];

    private const BEFORE_HTML_TO_HEAD = ['body' => true, 'br' => true, 'head' => true, 'html' => true];
    private const IN_HEAD_EMPTY = ['base' => true, 'basefont' => true, 'bgsound' => true, 'link' => true];
    private const IN_HEAD_END = ['body' => true, 'br' => true, 'html' => true];
    private const AFTER_HEAD_BODY = ['body' => true, 'br' => true, 'html' => true];
    private const IN_BODY_START_TO_HEAD = ['base' => true, 'basefont' => true, 'bgsound' => true, 'link' => true,
        'meta' => true, 'noframes' => true, 'script' => true, 'style' => true, 'template' => true, 'title' => true];
    private const IN_BODY_START_P_CLOSERS = ['address' => true, 'article' => true, 'aside' => true,
        'blockquote' => true, 'center' => true, 'details' => true, 'dialog' => true, 'dir' => true, 'div' => true,
        'dl' => true, 'fieldset' => true, 'figcaption' => true, 'figure' => true, 'footer' => true, 'header' => true,
        'hgroup' => true, 'main' => true, 'menu' => true, 'nav' => true, 'ol' => true, 'p' => true, 'search' => true,
        'section' => true, 'summary' => true, 'ul' => true];
    private const LI_BREAKERS = ['address' => true, 'div' => true, 'p' => true];
    private const DD_DT = ['dd' => true, 'dt' => true];
    private const APPLETS = ['applet' => true, 'marquee' => true, 'object' => true];
    private const MEDIA_TAGS = ['param' => true, 'source' => true, 'track' => true];
    private const IN_BODY_START_DROP = ['caption' => true, 'col' => true, 'colgroup' => true, 'frame' => true,
        'head' => true, 'tbody' => true, 'td' => true, 'tfoot' => true, 'th' => true, 'thead' => true, 'tr' => true];
    private const IN_BODY_END_CLOSERS = ['address' => true, 'article' => true, 'aside' => true, 'blockquote' => true,
        'button' => true, 'center' => true, 'details' => true, 'dialog' => true, 'dir' => true, 'div' => true,
        'dl' => true, 'fieldset' => true, 'figcaption' => true, 'figure' => true, 'footer' => true, 'header' => true,
        'hgroup' => true, 'listing' => true, 'main' => true, 'menu' => true, 'nav' => true, 'ol' => true, 'pre' => true,
        'search' => true, 'section' => true, 'select' => true, 'summary' => true, 'ul' => true];
    private const ADOPTION_FORMATTERS = ['a' => true, 'b' => true, 'big' => true, 'code' => true, 'em' => true,
        'font' => true, 'i' => true, 'nobr' => true, 's' => true, 'small' => true, 'strike' => true, 'strong' => true,
        'tt' => true, 'u' => true];
    private const TABLE_TO_BODY = ['tbody' => true, 'tfoot' => true, 'thead' => true];
    private const TABLE_ADD_BODY = ['td' => true, 'th' => true, 'tr' => true];
    private const TABLE_TO_HEAD = ['script' => true, 'style' => true, 'template' => true];
    private const CELL_NAMES = ['td' => true, 'th' => true];
    private const CELL_BODY = ['body' => true, 'caption' => true, 'col' => true, 'colgroup' => true, 'html' => true];
    private const CELL_TABLE = ['table' => true, 'tbody' => true, 'tfoot' => true, 'thead' => true, 'tr' => true];
    private const CELL_COL = ['caption' => true, 'col' => true, 'colgroup' => true, 'tbody' => true, 'td' => true,
        'tfoot' => true, 'th' => true, 'thead' => true, 'tr' => true];
    private const TABLE_END_ERR = ['body' => true, 'caption' => true, 'col' => true, 'colgroup' => true,
        'html' => true, 'tbody' => true, 'td' => true, 'tfoot' => true, 'th' => true, 'thead' => true, 'tr' => true];
    private const TABLE_FOSTER = ['table' => true, 'tbody' => true, 'tfoot' => true, 'thead' => true, 'tr' => true];
    private const TABLE_BODY_EXIT = ['caption' => true, 'col' => true, 'colgroup' => true, 'tbody' => true,
        'tfoot' => true, 'thead' => true];
    private const TABLE_BODY_END_IGNORE = ['body' => true, 'caption' => true, 'col' => true, 'colgroup' => true,
        'html' => true, 'td' => true, 'th' => true, 'tr' => true];
    private const ROW_MISSING = ['caption' => true, 'col' => true, 'colgroup' => true, 'tbody' => true,
        'tfoot' => true, 'thead' => true, 'tr' => true];
    private const ROW_IGNORE = ['body' => true, 'caption' => true, 'col' => true, 'colgroup' => true, 'html' => true,
        'td' => true, 'th' => true];
    private const TABLE_END_IGNORE = ['tbody' => true, 'tfoot' => true, 'thead' => true];
    private const CAPTION_IGNORE = ['body' => true, 'col' => true, 'colgroup' => true, 'html' => true,
        'tbody' => true, 'td' => true, 'tfoot' => true, 'th' => true, 'thead' => true, 'tr' => true];
    private const TEMPLATE_TO_HEAD = ['base' => true, 'basefont' => true, 'bgsound' => true, 'link' => true,
        'meta' => true, 'noframes' => true, 'script' => true, 'style' => true, 'template' => true, 'title' => true];
    private const TEMPLATE_TO_TABLE = ['caption' => true, 'colgroup' => true, 'tbody' => true, 'tfoot' => true,
        'thead' => true];
    private const FOREIGN_TO_HTML = ['b' => true, 'big' => true, 'blockquote' => true, 'body' => true, 'br' => true,
        'center' => true, 'code' => true, 'dd' => true, 'div' => true, 'dl' => true, 'dt' => true, 'em' => true,
        'embed' => true, 'h1' => true, 'h2' => true, 'h3' => true, 'h4' => true, 'h5' => true, 'h6' => true,
        'head' => true, 'hr' => true, 'i' => true, 'img' => true, 'li' => true, 'listing' => true, 'menu' => true,
        'meta' => true, 'nobr' => true, 'ol' => true, 'p' => true, 'pre' => true, 'ruby' => true, 's' => true,
        'small' => true, 'span' => true, 'strike' => true, 'strong' => true, 'sub' => true, 'sup' => true,
        'table' => true, 'tt' => true, 'u' => true, 'ul' => true, 'var' => true];

    private Tokenizer $tk;
    private Node $doc;

    /** @var list<Node> */
    private array $stack = [];
    private int $state = self::INITIAL;
    private int $origState = self::INITIAL;
    private ?Node $headEl = null;
    private ?Node $formEl = null;
    private ?Node $contextEl = null;
    private ?Node $fragRoot = null;
    /** @var list<Node|null> null 为作用域标记 */
    private array $formatting = [];
    /** @var list<int> */
    private array $tmplModes = [];
    /** noscript 岛的边界元素；为 null 时不在 noscript 里 */
    private ?Node $noscriptBoundary = null;
    private ?Node $noscriptSavedForm = null;
    /** @var list<Token> 表格里暂存的字符令牌 */
    private array $pending = [];

    private bool $framesetOk = true;
    private bool $fosterInserts = false;
    private bool $fragmentParsing = false;

    /** @var array<string, bool> 见过自闭合写法的外来标签（Jsoup 的 Tag 在一次解析内共享） */
    public array $seen = [];

    public function __construct(string $input)
    {
        $this->doc = new Node(Node::DOCUMENT);
        $this->tk = new Tokenizer($input, $this);
    }

    /** 对应 Jsoup.parse(html)。 */
    public function parseDocument(): Node
    {
        $this->run();
        return $this->doc;
    }

    /** 对应 Jsoup.parseBodyFragment(html)：以 body 为上下文解析，返回装着结果的 body 副本。 */
    public function parseBodyFragment(): Node
    {
        $this->fragmentParsing = true;
        $context = Node::element('body', 'body', Node::NS_HTML);
        $this->contextEl = $context;
        $this->fragRoot = Node::element('html', 'html', Node::NS_HTML);
        $this->doc->appendChild($context);
        $this->push($this->fragRoot);
        $this->resetInsertionMode();
        $this->run();
        return $context;
    }

    private function run(): void
    {
        while (true) {
            $tok = $this->readToken();
            $this->process($tok);
            if ($tok === $this->tk->charPending) {
                $tok->resetChar();
            }
            if ($tok->typ === Token::EOF) {
                return;
            }
        }
    }

    /** 对应 HtmlTreeBuilder#readToken：在逐字符处理空白的插入模式里，先把前导空白单独读出来。 */
    private function readToken(): Token
    {
        if ($this->noscriptBoundary === null && $this->useCurrentOrForeignInsert($this->tk->charPending)) {
            switch ($this->state) {
                case self::INITIAL:
                case self::BEFORE_HTML:
                case self::BEFORE_HEAD:
                case self::IN_HEAD:
                case self::AFTER_HEAD:
                case self::IN_COLUMN_GROUP:
                case self::AFTER_BODY:
                case self::AFTER_AFTER_BODY:
                case self::AFTER_AFTER_FRAMESET:
                    return $this->tk->readWhitespace();
            }
        }
        return $this->tk->read();
    }

    private function process(Token $t): bool
    {
        if ($this->noscriptBoundary !== null && $this->state !== self::TEXT) {
            return $this->processNoscriptToken($t);
        }
        if ($this->useCurrentOrForeignInsert($t)) {
            return $this->processState($this->state, $t);
        }
        return $this->processState(self::FOREIGN, $t);
    }

    private function transition(int $s): void
    {
        $this->state = $s;
    }

    private function markInsertionMode(): void
    {
        $this->origState = $this->state;
    }

    private function processStartTag(string $name): bool
    {
        return $this->process(Token::start($name));
    }

    private function processEndTag(string $name): bool
    {
        return $this->process(Token::end($name));
    }

    // ----- 栈 -----

    public function hasCurrentElement(): bool
    {
        return $this->stack !== [];
    }

    private function currentElement(): Node
    {
        return $this->stack[\count($this->stack) - 1];
    }

    private function currentElOrDoc(): Node
    {
        return $this->stack !== [] ? $this->currentElement() : $this->doc;
    }

    private function push(Node $el): void
    {
        $this->stack[] = $el;
    }

    private function pop(): ?Node
    {
        return array_pop($this->stack);
    }

    /** @phpstan-impure */
    private function currentElementIs(string $name): bool
    {
        return $this->currentElementIsNs($name, Node::NS_HTML);
    }

    /** @phpstan-impure */
    private function currentElementIsNs(string $name, string $ns): bool
    {
        if ($this->stack === []) {
            return false;
        }
        $c = $this->currentElement();
        return $c->norm === $name && $c->ns === $ns;
    }

    private function adjustedCurrentElement(): Node
    {
        if ($this->fragmentParsing && \count($this->stack) === 1 && $this->contextEl !== null) {
            return $this->contextEl;
        }
        return $this->currentElement();
    }

    public function currentElNs(): string
    {
        return $this->adjustedCurrentElement()->ns;
    }

    private function getFromStack(string $name): ?Node
    {
        for ($i = \count($this->stack) - 1; $i >= 0; $i--) {
            if ($this->stack[$i]->isHtmlNamed($name)) {
                return $this->stack[$i];
            }
        }
        return null;
    }

    private function onStack(string $name): bool
    {
        return $this->getFromStack($name) !== null;
    }

    private function onStackEl(Node $el): bool
    {
        foreach ($this->stack as $n) {
            if ($n === $el) {
                return true;
            }
        }
        return false;
    }

    private function removeFromStack(Node $el): bool
    {
        for ($i = \count($this->stack) - 1; $i >= 0; $i--) {
            if ($this->stack[$i] === $el) {
                array_splice($this->stack, $i, 1);
                return true;
            }
        }
        return false;
    }

    private function popStackToClose(string $name): ?Node
    {
        for ($i = \count($this->stack) - 1; $i >= 0; $i--) {
            $el = $this->pop();
            if ($el !== null && $el->isHtmlNamed($name)) {
                return $el;
            }
        }
        return null;
    }

    private function popStackToCloseAnyNamespace(string $name): void
    {
        for ($i = \count($this->stack) - 1; $i >= 0; $i--) {
            if ($this->pop()?->norm === $name) {
                return;
            }
        }
    }

    /**
     * @param array<string, true> $names
     */
    private function popStackToCloseSet(array $names): void
    {
        for ($i = \count($this->stack) - 1; $i >= 0; $i--) {
            $el = $this->pop();
            if ($el !== null && $el->isHtml() && isset($names[$el->norm])) {
                break;
            }
        }
    }

    private function clearStackToContext(string ...$names): void
    {
        for ($i = \count($this->stack) - 1; $i >= 0; $i--) {
            $next = $this->stack[$i];
            if ($next->isHtml() && ($next->norm === 'html' || \in_array($next->norm, $names, true))) {
                break;
            }
            $this->pop();
        }
    }

    private function clearStackToTableContext(): void
    {
        $this->clearStackToContext('table', 'template');
    }

    private function clearStackToTableBodyContext(): void
    {
        $this->clearStackToContext('tbody', 'tfoot', 'thead', 'template');
    }

    private function clearStackToTableRowContext(): void
    {
        $this->clearStackToContext('tr', 'template');
    }

    private function insertOnStackAfter(Node $after, Node $in): void
    {
        for ($j = \count($this->stack) - 1; $j >= 0; $j--) {
            if ($this->stack[$j] === $after) {
                array_splice($this->stack, $j + 1, 0, [$in]);
                return;
            }
        }
        $this->stack[] = $in;
    }

    // ----- 作用域 -----

    private function inSpecificScope(string $target, int $boundary): bool
    {
        for ($i = \count($this->stack) - 1; $i >= 0; $i--) {
            $el = $this->stack[$i];
            if ($el->isHtmlNamed($target)) {
                return true;
            }
            if (($el->opts() & $boundary) !== 0) {
                return false;
            }
        }
        return false;
    }

    private function hasHeadingInScope(): bool
    {
        for ($i = \count($this->stack) - 1; $i >= 0; $i--) {
            $el = $this->stack[$i];
            if ($el->isHtml() && isset(self::HEADINGS[$el->norm])) {
                return true;
            }
            if (($el->opts() & Tags::OPT_SCOPE) !== 0) {
                return false;
            }
        }
        return false;
    }

    private function inScope(string $name): bool
    {
        return $this->inSpecificScope($name, Tags::OPT_SCOPE);
    }

    private function inScopeEl(Node $target): bool
    {
        for ($i = \count($this->stack) - 1; $i >= 0; $i--) {
            $el = $this->stack[$i];
            if ($el === $target) {
                return true;
            }
            if (($el->opts() & Tags::OPT_SCOPE) !== 0) {
                return false;
            }
        }
        return false;
    }

    private function inListItemScope(string $name): bool
    {
        return $this->inSpecificScope($name, Tags::OPT_SCOPE | Tags::OPT_LIST_SCOPE);
    }

    private function inButtonScope(string $name): bool
    {
        return $this->inSpecificScope($name, Tags::OPT_SCOPE | Tags::OPT_BUTTON_SCOPE);
    }

    private function inTableScope(string $name): bool
    {
        return $this->inSpecificScope($name, Tags::OPT_TABLE_SCOPE);
    }

    // ----- 隐含结束标签 -----

    private function generateImpliedEndTagsExcept(string $exclude): void
    {
        while ($this->stack !== [] && ($this->currentElement()->opts() & Tags::OPT_IMPLIED_END) !== 0) {
            if ($exclude !== '' && $this->currentElementIs($exclude)) {
                break;
            }
            $this->pop();
        }
    }

    private function generateImpliedEndTags(): void
    {
        $this->generateImpliedEndTagsThorough(false);
    }

    private function generateImpliedEndTagsThorough(bool $thorough): void
    {
        $opt = $thorough ? Tags::OPT_THOROUGH : Tags::OPT_IMPLIED_END;
        while ($this->stack !== [] && ($this->currentElement()->opts() & $opt) !== 0) {
            $this->pop();
        }
    }

    private function closeElement(string $name): void
    {
        $this->generateImpliedEndTagsExcept($name);
        $this->popStackToClose($name);
    }

    private function isSpecial(Node $el): bool
    {
        return ($el->opts() & Tags::OPT_SPECIAL) !== 0;
    }

    // ----- 元素与节点的创建、插入 -----

    private static function foreignTagName(string $name, string $ns): string
    {
        if ($ns === Node::NS_SVG) {
            foreach (self::SVG_TAGS as $s) {
                if (Jsoup::equalFold($s, $name)) {
                    return $s;
                }
            }
        }
        return strtolower($name);
    }

    private static function foreignAttrName(string $key, string $ns): string
    {
        if ($ns === Node::NS_SVG) {
            foreach (self::SVG_ATTRS as $s) {
                if (Jsoup::equalFold($s, $key)) {
                    return $s;
                }
            }
        } elseif ($ns === Node::NS_MATH && Jsoup::equalFold($key, 'definitionURL')) {
            return 'definitionURL';
        }
        return strtolower($key);
    }

    /** 对应 HtmlTreeBuilder#createElementFor：规范化属性名并按首个胜出去重。 */
    private function createElementFor(Token $start, string $ns): Node
    {
        if ($ns === Node::NS_HTML) {
            $el = Node::element($start->norm, $start->norm, $ns);
        } else {
            $el = Node::element($start->name->buf, $start->norm, $ns);
        }
        if ($start->attrs !== []) {
            $out = [];
            foreach ($start->attrs as $a) {
                $a['k'] = $ns === Node::NS_HTML ? strtolower($a['k']) : self::foreignAttrName($a['k'], $ns);
                $dup = false;
                foreach ($out as $b) {
                    if (Jsoup::equalFold($a['k'], $b['k'])) {
                        $dup = true;
                        break;
                    }
                }
                if (!$dup) {
                    $out[] = $a;
                }
            }
            $el->attrs = $out;
        }
        return $el;
    }

    private function doInsertElement(Node $el): void
    {
        // enforceStackDepthLimit：达到最大深度时先弹出最深的元素
        while (\count($this->stack) >= self::MAX_DEPTH) {
            $trimmed = $this->pop();
            if ($trimmed !== null) {
                $this->onStackPrunedForDepth($trimmed);
            }
        }
        $this->insertNode($el, $this->currentElOrDoc());
        $this->push($el);
    }

    private function onStackPrunedForDepth(Node $el): void
    {
        if ($el === $this->headEl) {
            $this->headEl = null;
        }
        if ($el === $this->formEl) {
            $this->formEl = null;
        }
        $this->removeFromActiveFormattingElements($el);
        if ($el->norm === 'template') {
            $this->clearFormattingElementsToLastMarker();
            if ($this->tmplModes !== []) {
                $this->popTemplateMode();
            }
            $this->resetInsertionMode();
        } elseif ($this->noscriptBoundary !== null && $el === $this->noscriptBoundary) {
            $this->restoreNoscriptState();
        }
    }

    private function markSeenSelfClose(Node $el): void
    {
        if ($el->ns !== Node::NS_HTML) {
            $this->seen[$el->ns . ':' . $el->name] = true;
        }
    }

    private function insertElementFor(Token $start): Node
    {
        $el = $this->createElementFor($start, Node::NS_HTML);
        $this->doInsertElement($el);
        if ($start->selfClosing) {
            $this->markSeenSelfClose($el);
        }
        if (isset(Tags::VOID[$el->norm])) {
            $this->pop();
        }
        return $el;
    }

    private function insertForeignElementFor(Token $start, string $ns): Node
    {
        $start->setName(self::foreignTagName($start->name->buf, $ns));
        $el = $this->createElementFor($start, $ns);
        $this->doInsertElement($el);
        if ($start->selfClosing) {
            $this->markSeenSelfClose($el);
            $this->pop();
        }
        return $el;
    }

    private function insertEmptyElementFor(Token $start): Node
    {
        $el = $this->createElementFor($start, Node::NS_HTML);
        $this->doInsertElement($el);
        $this->pop();
        return $el;
    }

    private function insertFormElement(Token $start, bool $onStack): Node
    {
        $el = $this->createElementFor($start, Node::NS_HTML);
        if (!$this->isParsingTemplateContents()) {
            $this->formEl = $el;
        }
        $this->doInsertElement($el);
        if (!$onStack) {
            $this->pop();
        }
        return $el;
    }

    /** 解析器内部的 html 根只用于树构建，片段内容属于 context 副本。 */
    private function insertionTarget(Node $target): Node
    {
        if ($target === $this->fragRoot && $this->contextEl !== null) {
            return $this->contextEl;
        }
        return $target;
    }

    private function insertNode(Node $n, Node $target): void
    {
        if ($this->fosterInserts && $target->isHtml() && isset(self::TABLE_FOSTER[$target->norm])) {
            $this->insertInFosterParent($n);
        } else {
            $this->insertionTarget($target)->appendChild($n);
        }
    }

    private function insertInFosterParent(Node $n): void
    {
        for ($pos = \count($this->stack) - 1; $pos >= 0; $pos--) {
            $el = $this->stack[$pos];
            if ($el->isHtmlNamed('template')) {
                $el->appendChild($n);
                return;
            }
            if ($el->isHtmlNamed('table')) {
                if ($el->parent !== null) {
                    $el->before($n);
                } else {
                    $this->insertionTarget($this->stack[$pos - 1])->appendChild($n);
                }
                return;
            }
        }
        $this->insertionTarget($this->stack[0])->appendChild($n);
    }

    /** 把节点移到 adoption agency 的插入位置。 */
    private function insertAdopted(Node $n, Node $target): void
    {
        if ($this->fosterInserts && $target->isHtml() && isset(self::TABLE_FOSTER[$target->norm])) {
            for ($pos = \count($this->stack) - 1; $pos >= 0; $pos--) {
                $el = $this->stack[$pos];
                if ($el->isHtmlNamed('template')) {
                    self::insertAdoptedInto($n, $el, null);
                    return;
                }
                if ($el->isHtmlNamed('table')) {
                    if ($el->parent !== null) {
                        self::insertAdoptedInto($n, $el->parent, $el);
                    } else {
                        self::insertAdoptedInto($n, $this->insertionTarget($this->stack[$pos - 1]), null);
                    }
                    return;
                }
            }
            $target = $this->stack[0];
        }
        self::insertAdoptedInto($n, $this->insertionTarget($target), null);
    }

    private static function insertAdoptedInto(Node $n, Node $parent, ?Node $before): void
    {
        if ($n->parent !== null) {
            $n->detach();
        }
        if ($before !== null && $before->parent !== $parent) {
            return;
        }
        if ($parent->kind === Node::DOCUMENT && self::childElementCount($parent) !== 0) {
            return;
        }
        for ($a = $parent; $a !== null; $a = $a->parent) {
            if ($a === $n) {
                return;
            }
        }
        if ($before === null) {
            $parent->appendChild($n);
        } else {
            $before->before($n);
        }
    }

    private static function childElementCount(Node $n): int
    {
        $c = 0;
        foreach ($n->children as $ch) {
            if ($ch->kind === Node::ELEMENT) {
                $c++;
            }
        }
        return $c;
    }

    private function insertCommentNode(Token $t): void
    {
        $this->insertCommentNodeTo($t, $this->currentElOrDoc());
    }

    private function insertCommentNodeTo(Token $t, Node $target): void
    {
        if ($t->isPI) {
            $n = Node::withData(Node::PI, $t->data->buf);
            $n->target = $t->target->buf;
        } else {
            $n = Node::withData(Node::COMMENT, $t->data->buf);
        }
        $this->insertionTarget($target)->appendChild($n);
    }

    private function insertCharacterNode(Token $t, bool $replace = false): void
    {
        $t->normalizeNulls($replace);
        if ($t->data->buf === '') {
            return;
        }
        $target = $this->currentElOrDoc();
        $n = self::createCharacterNode($t, $this->insertionTarget($target));
        $this->insertNode($n, $target);
    }

    private function insertCharacterToElement(Token $t, Node $el): void
    {
        $target = $this->insertionTarget($el);
        $target->appendChild(self::createCharacterNode($t, $target));
    }

    private static function createCharacterNode(Token $t, Node $target): Node
    {
        if ($t->isCData) {
            return Node::withData(Node::CDATA, $t->data->buf);
        }
        if ($target->isDataTag()) {
            return Node::withData(Node::DATA, $t->data->buf);
        }
        return Node::withData(Node::TEXT, $t->data->buf);
    }

    // ----- 前景/外来内容分派 -----

    private static function isMathmlTextIntegration(Node $el): bool
    {
        return $el->ns === Node::NS_MATH
            && ($el->norm === 'mi' || $el->norm === 'mn' || $el->norm === 'mo' || $el->norm === 'ms' || $el->norm === 'mtext');
    }

    private static function isHtmlIntegration(Node $el): bool
    {
        if ($el->ns === Node::NS_MATH && $el->norm === 'annotation-xml') {
            $enc = strtolower($el->attrOf('encoding'));
            if ($enc === 'text/html' || $enc === 'application/xhtml+xml') {
                return true;
            }
        }
        return $el->ns === Node::NS_SVG && ($el->name === 'desc' || $el->name === 'foreignObject' || $el->name === 'title');
    }

    private function useCurrentOrForeignInsert(Token $t): bool
    {
        if ($this->stack === []) {
            return true;
        }
        $el = $this->adjustedCurrentElement();
        if ($el->ns === Node::NS_HTML) {
            return true;
        }
        if (self::isMathmlTextIntegration($el)) {
            if ($t->isStartTag() && $t->norm !== 'mglyph' && $t->norm !== 'malignmark') {
                return true;
            }
            if ($t->isCharacter()) {
                return true;
            }
        }
        if ($el->ns === Node::NS_MATH && $el->norm === 'annotation-xml' && $t->isStartTag() && $t->norm === 'svg') {
            return true;
        }
        if (self::isHtmlIntegration($el) && ($t->isStartTag() || $t->isCharacter())) {
            return true;
        }
        return $t->isEof();
    }

    // ----- 重置插入模式 -----

    private function resetInsertionMode(): bool
    {
        $orig = $this->state;
        if ($this->stack === []) {
            $this->transition(self::IN_BODY);
        }
        for ($pos = \count($this->stack) - 1; $pos >= 0; $pos--) {
            $last = $pos === 0;
            $node = $this->stack[$pos];
            if ($last && $this->fragmentParsing) {
                $node = $this->contextEl;
            }
            $name = $node !== null && $node->isHtml() ? $node->norm : '';
            switch ($name) {
                case 'td':
                case 'th':
                    if (!$last) {
                        $this->transition(self::IN_CELL);
                        return $this->state !== $orig;
                    }
                    break;
                case 'tr':
                    $this->transition(self::IN_ROW);
                    return $this->state !== $orig;
                case 'tbody':
                case 'thead':
                case 'tfoot':
                    $this->transition(self::IN_TABLE_BODY);
                    return $this->state !== $orig;
                case 'caption':
                    $this->transition(self::IN_CAPTION);
                    return $this->state !== $orig;
                case 'colgroup':
                    $this->transition(self::IN_COLUMN_GROUP);
                    return $this->state !== $orig;
                case 'table':
                    $this->transition(self::IN_TABLE);
                    return $this->state !== $orig;
                case 'template':
                    $this->transition($this->currentTemplateMode());
                    return $this->state !== $orig;
                case 'head':
                    if (!$last) {
                        $this->transition(self::IN_HEAD);
                        return $this->state !== $orig;
                    }
                    break;
                case 'body':
                    $this->transition(self::IN_BODY);
                    return $this->state !== $orig;
                case 'frameset':
                    $this->transition(self::IN_FRAMESET);
                    return $this->state !== $orig;
                case 'html':
                    $this->transition($this->headEl === null ? self::BEFORE_HEAD : self::AFTER_HEAD);
                    return $this->state !== $orig;
            }
            if ($last) {
                $this->transition(self::IN_BODY);
                break;
            }
        }
        return $this->state !== $orig;
    }

    /** 对应 HtmlTreeBuilder#resetBody：AfterBody 之后又来内容时，把 body 放回栈并回到 InBody。 */
    private function resetBody(): void
    {
        if (!$this->onStack('body')) {
            $b = self::findBody($this->doc);
            if ($b !== null) {
                $this->push($b);
            }
        }
        $this->transition(self::IN_BODY);
    }

    private static function findBody(Node $n): ?Node
    {
        foreach ($n->children as $c) {
            if ($c->kind !== Node::ELEMENT) {
                continue;
            }
            if ($c->norm === 'body') {
                return $c;
            }
            $r = self::findBody($c);
            if ($r !== null) {
                return $r;
            }
        }
        return null;
    }

    private function fragmentContextIs(string $name): bool
    {
        return $this->fragmentParsing && $this->contextEl !== null && $this->contextEl->isHtmlNamed($name);
    }

    private function isParsingTemplateContents(): bool
    {
        return $this->onStack('template') || $this->fragmentContextIs('template');
    }

    // ----- 活动格式化元素 -----

    private function lastFormattingElement(): ?Node
    {
        $n = \count($this->formatting);
        return $n > 0 ? $this->formatting[$n - 1] : null;
    }

    private function removeLastFormattingElement(): ?Node
    {
        return array_pop($this->formatting);
    }

    private function addFormattingElement(int $pos, ?Node $el): void
    {
        array_splice($this->formatting, $pos, 0, [$el]);
        if (\count($this->formatting) > self::MAX_FORMATTING_ELEMENTS) {
            array_shift($this->formatting);
        }
    }

    private function pushActiveFormattingElements(Node $in): void
    {
        $this->checkActiveFormattingElements($in);
        $this->addFormattingElement(\count($this->formatting), $in);
    }

    private function insertMarkerToFormattingElements(): void
    {
        $this->addFormattingElement(\count($this->formatting), null);
    }

    private function indexInFormatting(?Node $el): int
    {
        foreach ($this->formatting as $i => $n) {
            if ($n === $el) {
                return $i;
            }
        }
        return -1;
    }

    private function replaceFormattingElement(Node $out, Node $in, Node $bookmark): void
    {
        $pos = $this->indexInFormatting($bookmark);
        if ($pos === -1) {
            $this->removeFromActiveFormattingElements($out);
            $this->addFormattingElement(\count($this->formatting), $in);
        } elseif ($bookmark === $out) {
            array_splice($this->formatting, $pos, 1, [$in]);
        } else {
            $this->removeFromActiveFormattingElements($out);
            $this->addFormattingElement($this->indexInFormatting($bookmark) + 1, $in);
        }
    }

    /**
     * @param list<array{k: string, v: string, h: bool}> $a
     * @param list<array{k: string, v: string, h: bool}> $b
     */
    private static function sameAttrs(array $a, array $b): bool
    {
        if (\count($a) !== \count($b)) {
            return false;
        }
        foreach ($a as $x) {
            $here = 0;
            $there = 0;
            foreach ($a as $y) {
                if ($x['k'] === $y['k'] && $x['h'] === $y['h'] && $x['v'] === $y['v']) {
                    $here++;
                }
            }
            foreach ($b as $y) {
                if ($x['k'] === $y['k'] && $x['h'] === $y['h'] && $x['v'] === $y['v']) {
                    $there++;
                }
            }
            if ($here !== $there) {
                return false;
            }
        }
        return true;
    }

    /** 对应 Noah's Ark 子句：同名同属性的格式化元素最多留三个。 */
    private function checkActiveFormattingElements(Node $in): void
    {
        $numSeen = 0;
        $size = \count($this->formatting) - 1;
        $ceil = max(0, $size - self::MAX_USED_FORMATTING_ELEMENTS);
        for ($pos = $size; $pos >= $ceil; $pos--) {
            $el = $this->formatting[$pos];
            if ($el === null) {
                break;
            }
            if ($in->norm === $el->norm && self::sameAttrs($in->attrs, $el->attrs)) {
                $numSeen++;
            }
            if ($numSeen === 3) {
                array_splice($this->formatting, $pos, 1);
                break;
            }
        }
    }

    private static function recreateElement(Node $src): Node
    {
        $el = Node::element($src->name, $src->norm, $src->ns);
        $el->attrs = $src->attrs;
        return $el;
    }

    private function reconstructFormattingElements(): void
    {
        $last = $this->lastFormattingElement();
        if ($last === null || $this->onStackEl($last)) {
            return;
        }
        $size = \count($this->formatting);
        $ceil = max(0, $size - self::MAX_USED_FORMATTING_ELEMENTS);
        $pos = $size - 1;
        $skip = false;
        while (true) {
            if ($pos === $ceil) {
                $skip = true;
                break;
            }
            $pos--;
            $entry = $this->formatting[$pos];
            if ($entry === null || $this->onStackEl($entry)) {
                break;
            }
        }
        $entry = $this->formatting[$pos];
        while (true) {
            if (!$skip) {
                $pos++;
                $entry = $this->formatting[$pos];
            }
            $skip = false;
            if ($entry === null) {
                break;
            }
            $newEl = self::recreateElement($entry);
            $this->doInsertElement($newEl);
            array_splice($this->formatting, $pos, 1, [$newEl]);
            if ($pos === $size - 1) {
                break;
            }
        }
    }

    private function clearFormattingElementsToLastMarker(): void
    {
        while ($this->formatting !== []) {
            if ($this->removeLastFormattingElement() === null) {
                break;
            }
        }
    }

    private function removeFromActiveFormattingElements(Node $el): void
    {
        for ($pos = \count($this->formatting) - 1; $pos >= 0; $pos--) {
            if ($this->formatting[$pos] === $el) {
                array_splice($this->formatting, $pos, 1);
                break;
            }
        }
    }

    private function isInActiveFormattingElements(Node $el): bool
    {
        return $this->indexInFormatting($el) >= 0;
    }

    private function getActiveFormattingElement(string $name): ?Node
    {
        for ($pos = \count($this->formatting) - 1; $pos >= 0; $pos--) {
            $next = $this->formatting[$pos];
            if ($next === null) {
                break;
            }
            if ($next->norm === $name) {
                return $next;
            }
        }
        return null;
    }

    private function replaceActiveFormattingElement(Node $out, Node $in): void
    {
        for ($i = \count($this->formatting) - 1; $i >= 0; $i--) {
            if ($this->formatting[$i] === $out) {
                array_splice($this->formatting, $i, 1, [$in]);
                return;
            }
        }
    }

    // ----- 模板插入模式 -----

    private function pushTemplateMode(int $s): void
    {
        $this->tmplModes[] = $s;
    }

    private function popTemplateMode(): void
    {
        array_pop($this->tmplModes);
    }

    private function currentTemplateMode(): int
    {
        return $this->tmplModes[\count($this->tmplModes) - 1];
    }

    // ----- noscript：作为普通标记解析的「岛」 -----

    private function startNoscript(Token $start): void
    {
        $boundary = $this->insertElementFor($start);
        $this->noscriptBoundary = $boundary;
        $this->noscriptSavedForm = $this->formEl;
        $this->formEl = null;
    }

    private function restoreNoscriptState(): void
    {
        $this->formEl = $this->noscriptSavedForm;
        $this->noscriptBoundary = null;
        $this->noscriptSavedForm = null;
    }

    private function inNoscriptScope(string $name): bool
    {
        if ($this->noscriptBoundary === null) {
            return false;
        }
        for ($pos = \count($this->stack) - 1; $pos >= 0; $pos--) {
            $el = $this->stack[$pos];
            if ($el === $this->noscriptBoundary) {
                return false;
            }
            if ($el->norm === $name) {
                return true;
            }
        }
        return false;
    }

    private function endNoscript(): void
    {
        $boundary = -1;
        for ($pos = \count($this->stack) - 1; $pos >= 0; $pos--) {
            if ($this->stack[$pos] === $this->noscriptBoundary) {
                $boundary = $pos;
                break;
            }
        }
        if ($boundary === -1) {
            $this->restoreNoscriptState();
            return;
        }
        while (\count($this->stack) > $boundary) {
            $this->pop();
        }
        $this->restoreNoscriptState();
    }

    /** 对应 HtmlTreeBuilderState 的文本状态：返回 Tokenizer 状态，没有时为 null。 */
    private static function textState(string $norm, string $ns): ?int
    {
        if ($ns === Node::NS_HTML) {
            if (isset(Tags::RCDATA[$norm])) {
                return Tokenizer::RCDATA;
            }
            if (isset(Tags::DATA[$norm])) {
                return Tokenizer::RAWTEXT;
            }
        } elseif ($ns === Node::NS_SVG && $norm === 'script') {
            return Tokenizer::RAWTEXT;
        }
        return null;
    }

    private function processNoscriptToken(Token $t): bool
    {
        switch ($t->typ) {
            case Token::START:
                return $this->insertNoscriptStartTag($t);
            case Token::END:
                return $this->closeNoscriptEndTag($t);
            case Token::COMMENT:
                $this->insertCommentNode($t);
                return true;
            case Token::CHAR:
                $this->insertCharacterNode($t);
                if (!Jsoup::isBlank($t->data->buf)) {
                    $this->framesetOk = false;
                }
                return true;
            case Token::DOCTYPE:
                return false;
            default: // EOF
                $this->endNoscript();
                return $this->process($t);
        }
    }

    private function insertNoscriptStartTag(Token $start): bool
    {
        $textState = self::textState($start->norm, Node::NS_HTML);
        $el = $this->insertElementFor($start);
        if ($textState !== null) {
            if ($start->selfClosing) {
                if ($this->currentElement() === $el) {
                    $this->pop();
                }
            } else {
                $this->tk->transition($textState);
                $this->markInsertionMode();
                $this->transition(self::TEXT);
            }
        }
        $this->framesetOk = false;
        return true;
    }

    private function closeNoscriptEndTag(Token $end): bool
    {
        $name = $end->norm;
        if ($name === 'noscript' && $this->noscriptBoundary !== $this->fragRoot) {
            $this->endNoscript();
            return true;
        }
        if (!$this->inNoscriptScope($name)) {
            return false;
        }
        $this->popStackToClose($name);
        return true;
    }

    /** 对应 HtmlTreeBuilder#processWithFosterInserts：用 InBody 规则处理并开启 foster parenting。 */
    private function processWithFosterInserts(Token $t): void
    {
        $prev = $this->fosterInserts;
        $this->fosterInserts = true;
        $this->processState(self::IN_BODY, $t);
        $this->fosterInserts = $prev;
    }

    private function handleTextState(Token $start, ?int $st): void
    {
        if ($st !== null) {
            $this->tk->transition($st);
        }
        $this->markInsertionMode();
        $this->transition(self::TEXT);
        $this->insertElementFor($start);
    }

    /** 对应 HtmlTreeBuilderState#mergeAttributes：html、body 重复开始标签的属性并入已有元素（用未规范化的原始属性名）。 */
    private static function mergeAttributes(Token $src, Node $dest): void
    {
        if (!$src->attrList) {
            return;
        }
        foreach ($src->attrs as $a) {
            if (\count($dest->attrs) >= Token::MAX_ATTRIBUTES) {
                break;
            }
            if (!$dest->hasAttr($a['k'])) {
                // Attributes.put(Attribute) 以 getValue()（null 变为 ""）写入，无参数属性在这里变成 attr=""
                $a['h'] = true;
                $dest->attrs[] = $a;
            }
        }
    }

    // ========== HtmlTreeBuilderState ==========

    private static function isWhitespaceToken(Token $t): bool
    {
        return $t->typ === Token::CHAR && Jsoup::isBlank($t->data->buf);
    }

    private function processState(int $st, Token $t): bool
    {
        return match ($st) {
            self::INITIAL => $this->sInitial($t),
            self::BEFORE_HTML => $this->sBeforeHtml($t),
            self::BEFORE_HEAD => $this->sBeforeHead($t),
            self::IN_HEAD => $this->sInHead($t),
            self::AFTER_HEAD => $this->sAfterHead($t),
            self::IN_BODY => $this->sInBody($t),
            self::TEXT => $this->sText($t),
            self::IN_TABLE => $this->sInTable($t),
            self::IN_TABLE_TEXT => $this->sInTableText($t),
            self::IN_CAPTION => $this->sInCaption($t),
            self::IN_COLUMN_GROUP => $this->sInColumnGroup($t),
            self::IN_TABLE_BODY => $this->sInTableBody($t),
            self::IN_ROW => $this->sInRow($t),
            self::IN_CELL => $this->sInCell($t),
            self::IN_TEMPLATE => $this->sInTemplate($t),
            self::AFTER_BODY => $this->sAfterBody($t),
            self::IN_FRAMESET => $this->sInFrameset($t),
            self::AFTER_FRAMESET => $this->sAfterFrameset($t),
            self::AFTER_AFTER_BODY => $this->sAfterAfterBody($t),
            self::AFTER_AFTER_FRAMESET => $this->sAfterAfterFrameset($t),
            default => $this->sForeign($t),
        };
    }

    private function sInitial(Token $t): bool
    {
        if (self::isWhitespaceToken($t)) {
            return true;
        }
        if ($t->isComment()) {
            $this->insertCommentNode($t);
        } elseif ($t->isDoctype()) {
            $name = strtolower($t->dtName->buf);
            $n = new Node(Node::DOCTYPE);
            $n->dtName = $name;
            $n->pubSys = $t->pubSys;
            $n->publicId = $t->pubId->buf;
            $n->systemId = $t->sysId->buf;
            $this->doc->appendChild($n);
            if ($t->forceQuirks || $name !== 'html' || Jsoup::equalFold($n->publicId, 'HTML')) {
                $this->doc->quirks = true;
            }
            $this->transition(self::BEFORE_HTML);
        } else {
            $this->doc->quirks = true;
            $this->transition(self::BEFORE_HTML);
            return $this->process($t);
        }
        return true;
    }

    private function sBeforeHtml(Token $t): bool
    {
        $anythingElse = function () use ($t): bool {
            $this->processStartTag('html');
            $this->transition(self::BEFORE_HEAD);
            return $this->process($t);
        };
        if ($t->isDoctype()) {
            return false;
        }
        if ($t->isComment()) {
            $this->insertCommentNode($t);
        } elseif (self::isWhitespaceToken($t)) {
            $this->insertCharacterNode($t); // 超出规范：保留空白
        } elseif ($t->isStartTag() && $t->norm === 'html') {
            $this->insertElementFor($t);
            $this->transition(self::BEFORE_HEAD);
        } elseif ($t->isEndTag() && isset(self::BEFORE_HTML_TO_HEAD[$t->norm])) {
            return $anythingElse();
        } elseif ($t->isEndTag()) {
            return false;
        } else {
            return $anythingElse();
        }
        return true;
    }

    private function sBeforeHead(Token $t): bool
    {
        if (self::isWhitespaceToken($t)) {
            $this->insertCharacterNode($t); // 超出规范：保留空白
        } elseif ($t->isComment()) {
            $this->insertCommentNode($t);
        } elseif ($t->isDoctype()) {
            return false;
        } elseif ($t->isStartTag() && $t->norm === 'html') {
            return $this->processState(self::IN_BODY, $t);
        } elseif ($t->isStartTag() && $t->norm === 'head') {
            $this->headEl = $this->insertElementFor($t);
            $this->transition(self::IN_HEAD);
        } elseif ($t->isEndTag() && isset(self::BEFORE_HTML_TO_HEAD[$t->norm])) {
            $this->processStartTag('head');
            return $this->process($t);
        } elseif ($t->isEndTag()) {
            return false;
        } else {
            $this->processStartTag('head');
            return $this->process($t);
        }
        return true;
    }

    private function sInHead(Token $t): bool
    {
        $anythingElse = function () use ($t): bool {
            $this->processEndTag('head');
            return $this->process($t);
        };
        if (self::isWhitespaceToken($t)) {
            $this->insertCharacterNode($t); // 超出规范：保留空白
            return true;
        }
        switch ($t->typ) {
            case Token::COMMENT:
                $this->insertCommentNode($t);
                break;
            case Token::DOCTYPE:
                return false;
            case Token::START:
                $name = $t->norm;
                if ($name === 'html') {
                    return $this->processState(self::IN_BODY, $t);
                } elseif (isset(self::IN_HEAD_EMPTY[$name]) || $name === 'meta') {
                    $this->insertEmptyElementFor($t);
                } elseif ($name === 'title' || $name === 'noframes' || $name === 'style') {
                    $this->handleTextState($t, self::textState($name, Node::NS_HTML));
                } elseif ($name === 'noscript') {
                    $this->startNoscript($t);
                } elseif ($name === 'script') {
                    $this->handleTextState($t, Tokenizer::SCRIPT_DATA);
                } elseif ($name === 'head') {
                    return false;
                } elseif ($name === 'template') {
                    $this->insertElementFor($t);
                    $this->insertMarkerToFormattingElements();
                    $this->framesetOk = false;
                    $this->transition(self::IN_TEMPLATE);
                    $this->pushTemplateMode(self::IN_TEMPLATE);
                } else {
                    return $anythingElse();
                }
                break;
            case Token::END:
                $name = $t->norm;
                if ($name === 'head') {
                    $this->pop();
                    $this->transition(self::AFTER_HEAD);
                } elseif (isset(self::IN_HEAD_END[$name])) {
                    return $anythingElse();
                } elseif ($name === 'template') {
                    if ($this->onStack($name)) {
                        $this->generateImpliedEndTagsThorough(true);
                        $this->popStackToClose($name);
                        $this->clearFormattingElementsToLastMarker();
                        $this->popTemplateMode();
                        $this->resetInsertionMode();
                    }
                } else {
                    return false;
                }
                break;
            default:
                return $anythingElse();
        }
        return true;
    }

    private function sAfterHead(Token $t): bool
    {
        $anythingElse = function () use ($t): bool {
            $this->processStartTag('body');
            $this->framesetOk = true;
            return $this->process($t);
        };
        if (self::isWhitespaceToken($t)) {
            $this->insertCharacterNode($t);
        } elseif ($t->isComment()) {
            $this->insertCommentNode($t);
        } elseif ($t->isDoctype()) {
            // 忽略
        } elseif ($t->isStartTag()) {
            $name = $t->norm;
            if ($name === 'html') {
                return $this->processState(self::IN_BODY, $t);
            } elseif ($name === 'body') {
                $this->insertElementFor($t);
                $this->framesetOk = false;
                $this->transition(self::IN_BODY);
            } elseif ($name === 'frameset') {
                $this->insertElementFor($t);
                $this->transition(self::IN_FRAMESET);
            } elseif (isset(self::IN_BODY_START_TO_HEAD[$name])) {
                $head = $this->headEl;
                if ($head !== null) {
                    $this->push($head);
                }
                $this->processState(self::IN_HEAD, $t);
                if ($head !== null) {
                    $this->removeFromStack($head);
                }
            } elseif ($name === 'head') {
                return false;
            } else {
                $anythingElse();
            }
        } elseif ($t->isEndTag()) {
            $name = $t->norm;
            if (isset(self::AFTER_HEAD_BODY[$name])) {
                $anythingElse();
            } elseif ($name === 'template') {
                $this->processState(self::IN_HEAD, $t);
            } else {
                return false;
            }
        } else {
            $anythingElse();
        }
        return true;
    }

    private function sInBody(Token $t): bool
    {
        switch ($t->typ) {
            case Token::CHAR:
                $t->normalizeNulls(false);
                if ($t->data->buf === '') {
                    break;
                }
                $disable = $this->framesetOk && !self::isWhitespaceToken($t);
                $this->reconstructFormattingElements();
                $this->insertCharacterNode($t);
                if ($disable) {
                    $this->framesetOk = false;
                }
                break;
            case Token::COMMENT:
                $this->insertCommentNode($t);
                break;
            case Token::DOCTYPE:
                return false;
            case Token::START:
                return $this->inBodyStartTag($t);
            case Token::END:
                return $this->inBodyEndTag($t);
            case Token::EOF:
                if ($this->tmplModes !== []) {
                    return $this->processState(self::IN_TEMPLATE, $t);
                }
                break;
        }
        return true;
    }

    private function inBodyStartTag(Token $t): bool
    {
        $name = $t->norm;
        switch ($name) {
            case 'a':
                if ($this->getActiveFormattingElement('a') !== null) {
                    $this->processEndTag('a');
                    $remaining = $this->getFromStack('a');
                    if ($remaining !== null) {
                        $this->removeFromActiveFormattingElements($remaining);
                        $this->removeFromStack($remaining);
                    }
                }
                $this->reconstructFormattingElements();
                $this->pushActiveFormattingElements($this->insertElementFor($t));
                break;
            case 'span':
                $this->reconstructFormattingElements();
                $this->insertElementFor($t);
                break;
            case 'li':
                $this->framesetOk = false;
                for ($i = \count($this->stack) - 1; $i > 0; $i--) {
                    $el = $this->stack[$i];
                    if ($el->norm === 'li') {
                        $this->processEndTag('li');
                        break;
                    }
                    if ($this->isSpecial($el) && !isset(self::LI_BREAKERS[$el->norm])) {
                        break;
                    }
                }
                if ($this->inButtonScope('p')) {
                    $this->processEndTag('p');
                }
                $this->insertElementFor($t);
                break;
            case 'html':
                if ($this->onStack('template')) {
                    return false;
                }
                if ($this->stack !== []) {
                    self::mergeAttributes($t, $this->stack[0]);
                }
                break;
            case 'body':
                if (\count($this->stack) < 2 || !$this->stack[1]->isHtmlNamed('body') || $this->onStack('template')) {
                    return false;
                }
                $this->framesetOk = false;
                $body = $this->getFromStack('body');
                if ($body !== null) {
                    self::mergeAttributes($t, $body);
                }
                break;
            case 'frameset':
                if (\count($this->stack) < 2 || !$this->stack[1]->isHtmlNamed('body')) {
                    return false;
                }
                if (!$this->framesetOk) {
                    return false;
                }
                $second = $this->stack[1];
                if ($second->parent !== null) {
                    $second->detach();
                }
                $this->stack = \array_slice($this->stack, 0, 1);
                $this->insertElementFor($t);
                $this->transition(self::IN_FRAMESET);
                break;
            case 'form':
                if ($this->formEl !== null && !$this->isParsingTemplateContents()) {
                    return false;
                }
                if ($this->inButtonScope('p')) {
                    $this->closeElement('p');
                }
                $this->insertFormElement($t, true);
                break;
            case 'plaintext':
                if ($this->inButtonScope('p')) {
                    $this->processEndTag('p');
                }
                $this->insertElementFor($t);
                $this->tk->transition(Tokenizer::PLAINTEXT);
                break;
            case 'button':
                if ($this->inButtonScope('button')) {
                    $this->processEndTag('button');
                    $this->process($t);
                } else {
                    $this->reconstructFormattingElements();
                    $this->insertElementFor($t);
                    $this->framesetOk = false;
                }
                break;
            case 'nobr':
                $this->reconstructFormattingElements();
                if ($this->inScope('nobr')) {
                    $this->processEndTag('nobr');
                    $this->reconstructFormattingElements();
                }
                $this->pushActiveFormattingElements($this->insertElementFor($t));
                break;
            case 'table':
                if (!$this->doc->quirks && $this->inButtonScope('p')) {
                    $this->processEndTag('p');
                }
                $this->insertElementFor($t);
                $this->framesetOk = false;
                $this->transition(self::IN_TABLE);
                break;
            case 'input':
                if ($this->fragmentContextIs('select')) {
                    return false;
                }
                if ($this->inScope('select')) {
                    $this->popStackToClose('select');
                }
                $this->reconstructFormattingElements();
                $el = $this->insertEmptyElementFor($t);
                if (!Jsoup::equalFold($el->attrOf('type'), 'hidden')) {
                    $this->framesetOk = false;
                }
                break;
            case 'hr':
                if ($this->inButtonScope('p')) {
                    $this->processEndTag('p');
                }
                if ($this->inScope('select')) {
                    $this->generateImpliedEndTags();
                }
                $this->insertEmptyElementFor($t);
                $this->framesetOk = false;
                break;
            case 'image':
                // Jsoup 用 getFromStack("svg") 只查 HTML 命名空间，SVG 里的 svg 查不到，所以总是改成 img
                return $this->process($t->setName('img'));
            case 'textarea':
                $this->tk->ignoreLeadingLf();
                $this->framesetOk = false;
                $this->handleTextState($t, self::textState($name, Node::NS_HTML));
                break;
            case 'xmp':
                if ($this->inButtonScope('p')) {
                    $this->processEndTag('p');
                }
                $this->reconstructFormattingElements();
                $this->framesetOk = false;
                $this->handleTextState($t, self::textState($name, Node::NS_HTML));
                break;
            case 'iframe':
                $this->framesetOk = false;
                $this->handleTextState($t, self::textState($name, Node::NS_HTML));
                break;
            case 'noembed':
                $this->handleTextState($t, self::textState($name, Node::NS_HTML));
                break;
            case 'noscript':
                $this->reconstructFormattingElements();
                $this->startNoscript($t);
                break;
            case 'select':
                if ($this->fragmentContextIs('select')) {
                    return false;
                }
                if ($this->inScope('select')) {
                    $this->popStackToClose('select');
                    break;
                }
                $this->reconstructFormattingElements();
                $this->insertElementFor($t);
                $this->framesetOk = false;
                break;
            case 'math':
                $this->reconstructFormattingElements();
                $this->insertForeignElementFor($t, Node::NS_MATH);
                break;
            case 'svg':
                $this->reconstructFormattingElements();
                $this->insertForeignElementFor($t, Node::NS_SVG);
                break;
            case 'h1':
            case 'h2':
            case 'h3':
            case 'h4':
            case 'h5':
            case 'h6':
                if ($this->inButtonScope('p')) {
                    $this->processEndTag('p');
                }
                if ($this->stack !== [] && isset(self::HEADINGS[$this->currentElement()->norm])) {
                    $this->pop();
                }
                $this->insertElementFor($t);
                break;
            case 'pre':
            case 'listing':
                if ($this->inButtonScope('p')) {
                    $this->processEndTag('p');
                }
                $this->insertElementFor($t);
                $this->tk->ignoreLeadingLf();
                $this->framesetOk = false;
                break;
            case 'dd':
            case 'dt':
                $this->framesetOk = false;
                $bottom = \count($this->stack) - 1;
                $upper = $bottom >= 24 ? $bottom - 24 : 0;
                for ($i = $bottom; $i >= $upper; $i--) {
                    $el = $this->stack[$i];
                    if (isset(self::DD_DT[$el->norm])) {
                        $this->processEndTag($el->norm);
                        break;
                    }
                    if ($this->isSpecial($el) && !isset(self::LI_BREAKERS[$el->norm])) {
                        break;
                    }
                }
                if ($this->inButtonScope('p')) {
                    $this->processEndTag('p');
                }
                $this->insertElementFor($t);
                break;
            case 'option':
                if ($this->inScope('select')) {
                    $this->generateImpliedEndTagsExcept('optgroup');
                } elseif ($this->currentElementIs('option')) {
                    $this->processEndTag('option');
                }
                $this->reconstructFormattingElements();
                $this->insertElementFor($t);
                break;
            case 'optgroup':
                if ($this->inScope('select')) {
                    $this->generateImpliedEndTags();
                } elseif ($this->currentElementIs('option')) {
                    $this->processEndTag('option');
                }
                $this->reconstructFormattingElements();
                $this->insertElementFor($t);
                break;
            case 'rb':
            case 'rtc':
                if ($this->inScope('ruby')) {
                    $this->generateImpliedEndTags();
                }
                $this->insertElementFor($t);
                break;
            case 'rp':
            case 'rt':
                if ($this->inScope('ruby')) {
                    $this->generateImpliedEndTagsExcept('rtc');
                }
                $this->insertElementFor($t);
                break;
            case 'area':
            case 'br':
            case 'embed':
            case 'img':
            case 'keygen':
            case 'wbr':
                $this->reconstructFormattingElements();
                $this->insertEmptyElementFor($t);
                $this->framesetOk = false;
                break;
            case 'b':
            case 'big':
            case 'code':
            case 'em':
            case 'font':
            case 'i':
            case 's':
            case 'small':
            case 'strike':
            case 'strong':
            case 'tt':
            case 'u':
                $this->reconstructFormattingElements();
                $this->pushActiveFormattingElements($this->insertElementFor($t));
                break;
            default:
                if (isset(self::IN_BODY_START_TO_HEAD[$name])) {
                    return $this->processState(self::IN_HEAD, $t);
                }
                $st = self::textState($name, Node::NS_HTML);
                if ($st !== null) {
                    $this->handleTextState($t, $st);
                } elseif (isset(self::IN_BODY_START_P_CLOSERS[$name])) {
                    if ($this->inButtonScope('p')) {
                        $this->processEndTag('p');
                    }
                    $this->insertElementFor($t);
                } elseif (isset(self::APPLETS[$name])) {
                    $this->reconstructFormattingElements();
                    $this->insertElementFor($t);
                    $this->insertMarkerToFormattingElements();
                    $this->framesetOk = false;
                } elseif (isset(self::MEDIA_TAGS[$name])) {
                    $this->insertEmptyElementFor($t);
                } elseif (isset(self::IN_BODY_START_DROP[$name])) {
                    return false;
                } else {
                    $this->reconstructFormattingElements();
                    $this->insertElementFor($t);
                }
        }
        return true;
    }

    private function inBodyEndTag(Token $t): bool
    {
        $name = $t->norm;
        switch ($name) {
            case 'template':
                $this->processState(self::IN_HEAD, $t);
                break;
            case 'sarcasm':
            case 'span':
                return $this->anyOtherEndTag($t);
            case 'li':
                if (!$this->inListItemScope($name)) {
                    return false;
                }
                $this->generateImpliedEndTagsExcept($name);
                $this->popStackToClose($name);
                break;
            case 'body':
                if (!$this->inScope('body')) {
                    return false;
                }
                $this->transition(self::AFTER_BODY);
                break;
            case 'html':
                if (!$this->onStack('body')) {
                    return false;
                }
                $this->transition(self::AFTER_BODY);
                return $this->process($t);
            case 'form':
                if (!$this->isParsingTemplateContents()) {
                    $currentForm = $this->formEl;
                    $this->formEl = null;
                    if ($currentForm === null || !$this->inScope($name)) {
                        return false;
                    }
                    $this->generateImpliedEndTags();
                    $this->removeFromStack($currentForm);
                } else {
                    if (!$this->inScope($name)) {
                        return false;
                    }
                    $this->generateImpliedEndTags();
                    $this->popStackToClose($name);
                }
                break;
            case 'p':
                if (!$this->inButtonScope($name)) {
                    $this->processStartTag($name);
                    return $this->process($t);
                }
                $this->generateImpliedEndTagsExcept($name);
                $this->popStackToClose($name);
                break;
            case 'dd':
            case 'dt':
                if (!$this->inScope($name)) {
                    return false;
                }
                $this->generateImpliedEndTagsExcept($name);
                $this->popStackToClose($name);
                break;
            case 'h1':
            case 'h2':
            case 'h3':
            case 'h4':
            case 'h5':
            case 'h6':
                if (!$this->hasHeadingInScope()) {
                    return false;
                }
                $this->generateImpliedEndTagsExcept($name);
                $this->popStackToCloseSet(self::HEADINGS);
                break;
            case 'br':
                $this->processStartTag('br');
                return false;
            default:
                if (isset(self::ADOPTION_FORMATTERS[$name])) {
                    return $this->inBodyEndTagAdoption($t);
                }
                if (isset(self::IN_BODY_END_CLOSERS[$name])) {
                    if (!$this->inScope($name)) {
                        return false;
                    }
                    $this->generateImpliedEndTags();
                    $this->popStackToClose($name);
                } elseif (isset(self::APPLETS[$name])) {
                    // Jsoup 这里写的是 inScope("name")（字面量），照搬
                    if (!$this->inScope('name')) {
                        if (!$this->inScope($name)) {
                            return false;
                        }
                        $this->generateImpliedEndTags();
                        $this->popStackToClose($name);
                        $this->clearFormattingElementsToLastMarker();
                    }
                } else {
                    return $this->anyOtherEndTag($t);
                }
        }
        return true;
    }

    private function anyOtherEndTag(Token $t): bool
    {
        $name = $t->norm;
        if ($this->getFromStack($name) === null) {
            return false;
        }
        for ($pos = \count($this->stack) - 1; $pos >= 0; $pos--) {
            $node = $this->stack[$pos];
            if ($node->norm === $name) {
                $this->generateImpliedEndTagsExcept($name);
                $this->popStackToClose($name);
                break;
            }
            if ($this->isSpecial($node)) {
                return false;
            }
        }
        return true;
    }

    /** 对应 adoption agency 算法（Jsoup 的实现，外层最多 8 轮）。 */
    private function inBodyEndTagAdoption(Token $t): bool
    {
        $subject = $t->norm;
        if ($this->currentElementIs($subject) && !$this->isInActiveFormattingElements($this->currentElement())) {
            $this->pop();
            return true;
        }
        for ($outer = 0; $outer < 8; $outer++) {
            $formatEl = $this->getActiveFormattingElement($subject);
            if ($formatEl === null) {
                return $this->anyOtherEndTag($t);
            }
            $formatPos = -1;
            for ($i = \count($this->stack) - 1; $i >= 0; $i--) {
                if ($this->stack[$i] === $formatEl) {
                    $formatPos = $i;
                    break;
                }
            }
            if ($formatPos === -1) {
                $this->removeFromActiveFormattingElements($formatEl);
                return true;
            }
            if (!$this->inScopeEl($formatEl)) {
                return false;
            }
            $furthest = null;
            $blockPos = $formatPos + 1;
            for ($n = \count($this->stack); $blockPos < $n; $blockPos++) {
                $el = $this->stack[$blockPos];
                if ($this->isSpecial($el)) {
                    $furthest = $el;
                    break;
                }
            }
            if ($furthest === null) {
                while ($this->stack !== [] && $this->currentElement() !== $formatEl) {
                    $this->pop();
                }
                $this->pop();
                $this->removeFromActiveFormattingElements($formatEl);
                return true;
            }
            if ($formatPos === 0) {
                return true;
            }
            $commonAncestor = $this->stack[$formatPos - 1];
            $bookmark = $formatEl;
            $lastNode = $furthest;
            $inner = 0;
            for ($nodePos = $blockPos - 1; ; $nodePos--) {
                $inner++;
                if ($nodePos < 0 || $nodePos >= \count($this->stack)) {
                    return true;
                }
                $node = $this->stack[$nodePos];
                if ($node === $formatEl) {
                    break;
                }
                if ($inner > 3) {
                    $this->removeFromActiveFormattingElements($node);
                }
                if (!$this->isInActiveFormattingElements($node)) {
                    $this->removeFromStack($node);
                    continue;
                }
                $replacement = self::recreateElement($node);
                $this->replaceActiveFormattingElement($node, $replacement);
                array_splice($this->stack, $nodePos, 1, [$replacement]);
                $node = $replacement;
                if ($lastNode === $furthest) {
                    $bookmark = $node;
                }
                $node->appendChild($lastNode);
                $lastNode = $node;
            }
            $this->insertAdopted($lastNode, $commonAncestor);
            $replacement = self::recreateElement($formatEl);
            $replacement->appendChildren($furthest->children);
            $furthest->appendChild($replacement);
            $this->replaceFormattingElement($formatEl, $replacement, $bookmark);
            $this->removeFromStack($formatEl);
            $this->insertOnStackAfter($furthest, $replacement);
        }
        return true;
    }

    private function sText(Token $t): bool
    {
        if ($t->isCharacter()) {
            $this->insertCharacterNode($t);
        } elseif ($t->isEof()) {
            $this->pop();
            $this->transition($this->origState);
            if ($this->state === self::TEXT) {
                $this->transition(self::IN_BODY);
            }
            return $this->process($t);
        } elseif ($t->isEndTag()) {
            $this->pop();
            $this->transition($this->origState);
        }
        return true;
    }

    private function sInTable(Token $t): bool
    {
        $anythingElse = function () use ($t): bool {
            $this->processWithFosterInserts($t);
            return true;
        };
        if ($t->isCharacter() && $this->stack !== [] && isset(self::TABLE_FOSTER[$this->currentElement()->norm])) {
            $this->pending = [];
            $this->markInsertionMode();
            $this->transition(self::IN_TABLE_TEXT);
            return $this->process($t);
        }
        if ($t->isComment()) {
            $this->insertCommentNode($t);
            return true;
        }
        if ($t->isDoctype()) {
            return false;
        }
        if ($t->isStartTag()) {
            $name = $t->norm;
            if ($name === 'caption') {
                $this->clearStackToTableContext();
                $this->insertMarkerToFormattingElements();
                $this->insertElementFor($t);
                $this->transition(self::IN_CAPTION);
            } elseif ($name === 'colgroup') {
                $this->clearStackToTableContext();
                $this->insertElementFor($t);
                $this->transition(self::IN_COLUMN_GROUP);
            } elseif ($name === 'col') {
                $this->clearStackToTableContext();
                $this->processStartTag('colgroup');
                return $this->process($t);
            } elseif (isset(self::TABLE_TO_BODY[$name])) {
                $this->clearStackToTableContext();
                $this->insertElementFor($t);
                $this->transition(self::IN_TABLE_BODY);
            } elseif (isset(self::TABLE_ADD_BODY[$name])) {
                $this->clearStackToTableContext();
                $this->processStartTag('tbody');
                return $this->process($t);
            } elseif ($name === 'table') {
                if (!$this->inTableScope($name)) {
                    return false;
                }
                $this->popStackToClose($name);
                if (!$this->resetInsertionMode()) {
                    $this->insertElementFor($t);
                    return true;
                }
                return $this->process($t);
            } elseif (isset(self::TABLE_TO_HEAD[$name])) {
                return $this->processState(self::IN_HEAD, $t);
            } elseif ($name === 'noscript') {
                $this->startNoscript($t);
            } elseif ($name === 'input') {
                if (!($t->attrList && Jsoup::equalFold($t->attrGet('type'), 'hidden'))) {
                    return $anythingElse();
                }
                $this->insertEmptyElementFor($t);
            } elseif ($name === 'form') {
                if ($this->formEl !== null && !$this->isParsingTemplateContents()) {
                    return false;
                }
                $this->insertFormElement($t, false);
            } else {
                return $anythingElse();
            }
            return true;
        }
        if ($t->isEndTag()) {
            $name = $t->norm;
            if ($name === 'table') {
                if (!$this->inTableScope($name)) {
                    return false;
                }
                $this->popStackToClose('table');
                $this->resetInsertionMode();
            } elseif (isset(self::TABLE_END_ERR[$name])) {
                return false;
            } elseif ($name === 'template') {
                $this->processState(self::IN_HEAD, $t);
            } else {
                return $anythingElse();
            }
            return true;
        }
        if ($t->isEof()) {
            return $this->processState(self::IN_BODY, $t);
        }
        return $anythingElse();
    }

    private function sInTableText(Token $t): bool
    {
        if ($t->isCharacter()) {
            $t->normalizeNulls(false);
            if ($t->data->buf !== '') {
                $cp = new Token(Token::CHAR);
                $cp->hasNull = $t->hasNull;
                $cp->isCData = $t->isCData;
                $cp->data->set($t->data->buf);
                $this->pending[] = $cp;
            }
            return true;
        }
        if ($this->pending !== []) {
            foreach ($this->pending as $c) {
                if (!self::isWhitespaceToken($c)) {
                    $this->processWithFosterInserts($c);
                } else {
                    $this->insertCharacterNode($c);
                }
            }
            $this->pending = [];
        }
        $this->transition($this->origState);
        return $this->process($t);
    }

    private function sInCaption(Token $t): bool
    {
        if ($t->isEndTag() && $t->norm === 'caption') {
            if (!$this->inTableScope('caption')) {
                return false;
            }
            $this->generateImpliedEndTags();
            $this->popStackToClose('caption');
            $this->clearFormattingElementsToLastMarker();
            $this->transition(self::IN_TABLE);
        } elseif (($t->isStartTag() && isset(self::CELL_COL[$t->norm])) || ($t->isEndTag() && $t->norm === 'table')) {
            if (!$this->inTableScope('caption')) {
                return false;
            }
            $this->generateImpliedEndTagsThorough(false);
            $this->popStackToClose('caption');
            $this->clearFormattingElementsToLastMarker();
            $this->transition(self::IN_TABLE);
            $this->sInTable($t);
        } elseif ($t->isEndTag() && isset(self::CAPTION_IGNORE[$t->norm])) {
            return false;
        } else {
            return $this->processState(self::IN_BODY, $t);
        }
        return true;
    }

    private function sInColumnGroup(Token $t): bool
    {
        $anythingElse = function () use ($t): bool {
            if (!$this->currentElementIs('colgroup')) {
                return false;
            }
            $this->pop();
            $this->transition(self::IN_TABLE);
            $this->process($t);
            return true;
        };
        if (self::isWhitespaceToken($t)) {
            $this->insertCharacterNode($t);
            return true;
        }
        switch ($t->typ) {
            case Token::COMMENT:
                $this->insertCommentNode($t);
                break;
            case Token::DOCTYPE:
                break;
            case Token::START:
                switch ($t->norm) {
                    case 'html':
                        return $this->processState(self::IN_BODY, $t);
                    case 'col':
                        $this->insertEmptyElementFor($t);
                        break;
                    case 'template':
                        $this->processState(self::IN_HEAD, $t);
                        break;
                    default:
                        return $anythingElse();
                }
                break;
            case Token::END:
                switch ($t->norm) {
                    case 'colgroup':
                        if (!$this->currentElementIs('colgroup')) {
                            return false;
                        }
                        $this->pop();
                        $this->transition(self::IN_TABLE);
                        break;
                    case 'col':
                        return false;
                    case 'template':
                        $this->processState(self::IN_HEAD, $t);
                        break;
                    default:
                        return $anythingElse();
                }
                break;
            case Token::EOF:
                return $this->processState(self::IN_BODY, $t);
            default:
                return $anythingElse();
        }
        return true;
    }

    private function sInTableBody(Token $t): bool
    {
        $anythingElse = fn(): bool => $this->processState(self::IN_TABLE, $t);
        $exitTableBody = function () use ($t): bool {
            if (!($this->inTableScope('tbody') || $this->inTableScope('thead') || $this->inTableScope('tfoot'))) {
                return false;
            }
            $this->clearStackToTableBodyContext();
            $this->processEndTag($this->currentElement()->norm);
            return $this->process($t);
        };
        switch ($t->typ) {
            case Token::START:
                $name = $t->norm;
                if ($name === 'tr') {
                    $this->clearStackToTableBodyContext();
                    $this->insertElementFor($t);
                    $this->transition(self::IN_ROW);
                } elseif (isset(self::CELL_NAMES[$name])) {
                    $this->processStartTag('tr');
                    return $this->process($t);
                } elseif (isset(self::TABLE_BODY_EXIT[$name])) {
                    return $exitTableBody();
                } else {
                    return $anythingElse();
                }
                break;
            case Token::END:
                $name = $t->norm;
                if (isset(self::TABLE_END_IGNORE[$name])) {
                    if (!$this->inTableScope($name)) {
                        return false;
                    }
                    $this->clearStackToTableBodyContext();
                    $this->pop();
                    $this->transition(self::IN_TABLE);
                } elseif ($name === 'table') {
                    return $exitTableBody();
                } elseif (isset(self::TABLE_BODY_END_IGNORE[$name])) {
                    return false;
                } else {
                    return $anythingElse();
                }
                break;
            default:
                return $anythingElse();
        }
        return true;
    }

    private function sInRow(Token $t): bool
    {
        $anythingElse = fn(): bool => $this->processState(self::IN_TABLE, $t);
        if ($t->isStartTag()) {
            $name = $t->norm;
            if (isset(self::CELL_NAMES[$name])) {
                $this->clearStackToTableRowContext();
                $this->insertElementFor($t);
                $this->transition(self::IN_CELL);
                $this->insertMarkerToFormattingElements();
            } elseif (isset(self::ROW_MISSING[$name])) {
                if (!$this->inTableScope('tr')) {
                    return false;
                }
                $this->clearStackToTableRowContext();
                $this->pop();
                $this->transition(self::IN_TABLE_BODY);
                return $this->process($t);
            } else {
                return $anythingElse();
            }
        } elseif ($t->isEndTag()) {
            $name = $t->norm;
            if ($name === 'tr') {
                if (!$this->inTableScope($name)) {
                    return false;
                }
                $this->clearStackToTableRowContext();
                $this->pop();
                $this->transition(self::IN_TABLE_BODY);
            } elseif ($name === 'table') {
                if (!$this->inTableScope('tr')) {
                    return false;
                }
                $this->clearStackToTableRowContext();
                $this->pop();
                $this->transition(self::IN_TABLE_BODY);
                return $this->process($t);
            } elseif (isset(self::TABLE_TO_BODY[$name])) {
                if (!$this->inTableScope($name)) {
                    return false;
                }
                if (!$this->inTableScope('tr')) {
                    return false;
                }
                $this->clearStackToTableRowContext();
                $this->pop();
                $this->transition(self::IN_TABLE_BODY);
                return $this->process($t);
            } elseif (isset(self::ROW_IGNORE[$name])) {
                return false;
            } else {
                return $anythingElse();
            }
        } else {
            return $anythingElse();
        }
        return true;
    }

    private function closeCell(): void
    {
        if ($this->inTableScope('td')) {
            $this->processEndTag('td');
        } else {
            $this->processEndTag('th');
        }
    }

    private function sInCell(Token $t): bool
    {
        if ($t->isEndTag()) {
            $name = $t->norm;
            if (isset(self::CELL_NAMES[$name])) {
                if (!$this->inTableScope($name)) {
                    $this->transition(self::IN_ROW);
                    return false;
                }
                $this->generateImpliedEndTags();
                $this->popStackToClose($name);
                $this->clearFormattingElementsToLastMarker();
                $this->transition(self::IN_ROW);
            } elseif (isset(self::CELL_BODY[$name])) {
                return false;
            } elseif (isset(self::CELL_TABLE[$name])) {
                if (!$this->inTableScope($name)) {
                    return false;
                }
                $this->closeCell();
                return $this->process($t);
            } else {
                return $this->processState(self::IN_BODY, $t);
            }
        } elseif ($t->isStartTag() && isset(self::CELL_COL[$t->norm])) {
            if (!($this->inTableScope('td') || $this->inTableScope('th'))) {
                return false;
            }
            $this->closeCell();
            return $this->process($t);
        } else {
            return $this->processState(self::IN_BODY, $t);
        }
        return true;
    }

    private function switchTemplateMode(int $mode, Token $t): bool
    {
        $this->popTemplateMode();
        $this->pushTemplateMode($mode);
        $this->transition($mode);
        return $this->process($t);
    }

    private function sInTemplate(Token $t): bool
    {
        switch ($t->typ) {
            case Token::CHAR:
            case Token::COMMENT:
            case Token::DOCTYPE:
                $this->processState(self::IN_BODY, $t);
                break;
            case Token::START:
                $name = $t->norm;
                if (isset(self::TEMPLATE_TO_HEAD[$name])) {
                    $this->processState(self::IN_HEAD, $t);
                } elseif (isset(self::TEMPLATE_TO_TABLE[$name])) {
                    return $this->switchTemplateMode(self::IN_TABLE, $t);
                } elseif ($name === 'col') {
                    return $this->switchTemplateMode(self::IN_COLUMN_GROUP, $t);
                } elseif ($name === 'tr') {
                    return $this->switchTemplateMode(self::IN_TABLE_BODY, $t);
                } elseif ($name === 'td' || $name === 'th') {
                    return $this->switchTemplateMode(self::IN_ROW, $t);
                } else {
                    return $this->switchTemplateMode(self::IN_BODY, $t);
                }
                break;
            case Token::END:
                if ($t->norm !== 'template') {
                    return false;
                }
                $this->processState(self::IN_HEAD, $t);
                break;
            case Token::EOF:
                if (!$this->onStack('template')) {
                    return true;
                }
                while ($this->onStack('template')) {
                    $this->popStackToClose('template');
                    $this->clearFormattingElementsToLastMarker();
                    $this->popTemplateMode();
                    $this->resetInsertionMode();
                }
                return $this->process($t);
        }
        return true;
    }

    private function sAfterBody(Token $t): bool
    {
        $html = $this->getFromStack('html');
        if (self::isWhitespaceToken($t)) {
            // 超出规范：body 还在栈上，但空白要放到 html 节点里（即 </body> 之后）
            if ($html !== null) {
                $this->insertCharacterToElement($t, $html);
            } else {
                $this->processState(self::IN_BODY, $t);
            }
        } elseif ($t->isComment()) {
            if ($html !== null) {
                $this->insertCommentNodeTo($t, $html);
            } else {
                $this->insertCommentNode($t);
            }
        } elseif ($t->isDoctype()) {
            return false;
        } elseif ($t->isStartTag() && $t->norm === 'html') {
            return $this->processState(self::IN_BODY, $t);
        } elseif ($t->isEndTag() && $t->norm === 'html') {
            if ($this->fragmentParsing) {
                return false;
            }
            $this->transition(self::AFTER_AFTER_BODY);
        } elseif ($t->isEof()) {
            // 结束
        } else {
            $this->resetBody();
            return $this->process($t);
        }
        return true;
    }

    private function processFramesetCharacters(Token $t): void
    {
        $data = $t->data->buf;
        if (Jsoup::isBlank($data)) {
            $this->insertCharacterNode($t);
            return;
        }
        $ws = preg_replace('/[^ \t\n\f\r]+/', '', $data) ?? '';
        if ($ws !== '') {
            $t->data->set($ws);
            $t->hasNull = false;
            $this->insertCharacterNode($t);
        }
    }

    private function sInFrameset(Token $t): bool
    {
        if ($t->isCharacter()) {
            $this->processFramesetCharacters($t);
        } elseif ($t->isComment()) {
            $this->insertCommentNode($t);
        } elseif ($t->isDoctype()) {
            return false;
        } elseif ($t->isStartTag()) {
            switch ($t->norm) {
                case 'html':
                    return $this->processState(self::IN_BODY, $t);
                case 'frameset':
                    $this->insertElementFor($t);
                    break;
                case 'frame':
                    $this->insertEmptyElementFor($t);
                    break;
                case 'noframes':
                    return $this->processState(self::IN_HEAD, $t);
                default:
                    return false;
            }
        } elseif ($t->isEndTag() && $t->norm === 'frameset') {
            if (!$this->currentElementIs('frameset')) {
                return false;
            }
            $this->pop();
            if (!$this->fragmentParsing && !$this->currentElementIs('frameset')) {
                $this->transition(self::AFTER_FRAMESET);
            }
        } elseif ($t->isEof()) {
            if (!$this->currentElementIs('html')) {
                return true;
            }
        } else {
            return false;
        }
        return true;
    }

    private function sAfterFrameset(Token $t): bool
    {
        if ($t->isCharacter()) {
            $this->processFramesetCharacters($t);
        } elseif ($t->isComment()) {
            $this->insertCommentNode($t);
        } elseif ($t->isDoctype()) {
            return false;
        } elseif ($t->isStartTag() && $t->norm === 'html') {
            return $this->processState(self::IN_BODY, $t);
        } elseif ($t->isEndTag() && $t->norm === 'html') {
            $this->transition(self::AFTER_AFTER_FRAMESET);
        } elseif ($t->isStartTag() && $t->norm === 'noframes') {
            return $this->processState(self::IN_HEAD, $t);
        } elseif ($t->isEof()) {
            // 结束
        } else {
            return false;
        }
        return true;
    }

    private function sAfterAfterBody(Token $t): bool
    {
        if ($t->isComment()) {
            $this->insertCommentNodeTo($t, $this->doc);
        } elseif ($t->isDoctype() || ($t->isStartTag() && $t->norm === 'html')) {
            return $this->processState(self::IN_BODY, $t);
        } elseif (self::isWhitespaceToken($t)) {
            // 超出规范：body 和 html 还在栈上，但空白放到 </html> 之后（文档层）
            $this->insertCharacterToElement($t, $this->doc);
        } elseif ($t->isEof()) {
            // 结束
        } else {
            $this->resetBody();
            return $this->process($t);
        }
        return true;
    }

    private function sAfterAfterFrameset(Token $t): bool
    {
        if ($t->isComment()) {
            $this->insertCommentNodeTo($t, $this->doc);
        } elseif ($t->isDoctype() || self::isWhitespaceToken($t) || ($t->isStartTag() && $t->norm === 'html')) {
            return $this->processState(self::IN_BODY, $t);
        } elseif ($t->isEof()) {
            // 结束
        } elseif ($t->isStartTag() && $t->norm === 'noframes') {
            return $this->processState(self::IN_HEAD, $t);
        } else {
            return false;
        }
        return true;
    }

    private function sForeign(Token $t): bool
    {
        switch ($t->typ) {
            case Token::CHAR:
                $disable = $this->framesetOk && !Jsoup::isBlank(str_replace("\0", '', $t->data->buf));
                $this->insertCharacterNode($t, true);
                if ($disable) {
                    $this->framesetOk = false;
                }
                break;
            case Token::COMMENT:
                $this->insertCommentNode($t);
                break;
            case Token::DOCTYPE:
                break;
            case Token::START:
                if (isset(self::FOREIGN_TO_HTML[$t->norm])) {
                    return $this->breakoutToHtml($t);
                }
                if ($t->norm === 'font' && ($t->hasAttrIgnoreCase('color') || $t->hasAttrIgnoreCase('face') || $t->hasAttrIgnoreCase('size'))) {
                    return $this->breakoutToHtml($t);
                }
                $ns = $this->currentElNs();
                $this->insertForeignElementFor($t, $ns);
                if ($ns === Node::NS_SVG && $t->norm === 'script') {
                    $this->tk->transition(Tokenizer::SCRIPT_DATA);
                }
                break;
            case Token::END:
                if ($t->norm === 'br' || $t->norm === 'p') {
                    return $this->breakoutToHtml($t);
                }
                if ($t->norm === 'script' && $this->currentElementIsNs('script', Node::NS_SVG)) {
                    $this->pop();
                    return true;
                }
                $i = \count($this->stack) - 1;
                $el = $this->stack[$i];
                while ($i > 0) {
                    if ($el->norm === $t->norm) {
                        $this->popStackToCloseAnyNamespace($el->norm);
                        return true;
                    }
                    $i--;
                    $el = $this->stack[$i];
                    if ($el->isHtml()) {
                        return $this->processState($this->state, $t);
                    }
                }
                break;
        }
        return true;
    }

    private function breakoutToHtml(Token $t): bool
    {
        while ($this->stack !== []) {
            $cur = $this->currentElement();
            if ($cur->isHtml() || self::isMathmlTextIntegration($cur) || self::isHtmlIntegration($cur)) {
                break;
            }
            $this->pop();
        }
        return $this->processState($this->state, $t);
    }
}
