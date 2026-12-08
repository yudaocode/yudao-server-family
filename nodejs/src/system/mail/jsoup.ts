// 对应 MailTemplateServiceImpl#formatMailTemplateContent 在参数替换之后的 Jsoup 处理：
// 整篇文档按 Jsoup.parse、片段按 Jsoup.parseBodyFragment 解析，prettyPrint(false) 输出，<pre> 改写为 <div>。
//
// 本文件是 Go 版 go/internal/system/mail/jsoup.go 的 TypeScript 移植，函数与类型名尽量与 Go 版一一对应（jpTokenizer →
// JpTokenizer，jpBuilder → JpBuilder，jpPrinter → JpPrinter），便于逐段对照。Go 版本身是对 Jsoup 1.24.1 的
// Tokeniser、HtmlTreeBuilder、HtmlTreeBuilderState 与 Printer 的逐段移植，不依赖任何 HTML 解析库。
//
// 字符串模型：Jsoup 的 CharacterReader 按 Java char（UTF-16 码元）读取，这里同样按 JS 字符串的码元下标读取
// （charAt / charCodeAt / 下标循环，不使用 for…of 与 u 标志），补充字符被当作两个码元，与 Java 一致；
// 代理项半个码元可以由 &#xD800; 之类的数字引用产生，输出时孤立代理项写成 &#x..;，成对出现则还原成补充字符。
// 只做 ASCII 大小写折叠（Normalizer / asciiLowerCase），不使用 String#toLowerCase 的 Unicode 规则。
//
// 移植自 Jsoup 1.24.1：Copyright (c) 2009-2026 Jonathan Hedley <https://jsoup.org/>，MIT 许可，全文见同目录 NOTICE。
//
// 已知差异：
//   - 输入按 JS 字符串处理（Java 侧字符串来自 JSON 解码，同样是 UTF-16 字符串）；
//   - 除此之外，差分语料（手选、随机、变异共 8743 个用例，含 U+FFFF、NUL、CR、孤立代理项、超深嵌套、超多属性）
//     由 jsoup.spec.ts 逐字节比对。

import { JP_ENTITY_DATA } from './jsoup-entities.js';

/** jpDocumentPattern 对应 Java PATTERN_HTML_DOCUMENT：CASE_INSENSITIVE 只折叠 ASCII，\s 为 [ \t\n\v\f\r]。 */
const jpDocumentPattern = /<(?:!doctype|html|head|body)[ \t\n\v\f\r/>]/i;

/**
 * FormatHTML 对应 formatMailTemplateContent 中参数替换之后的步骤：空串原样返回；
 * 命中 PATTERN_HTML_DOCUMENT 时整篇解析并输出整篇，否则按 body 片段解析并只输出 body 的内部 HTML。
 * 所有 <pre> 改为不带属性的 <div>，<pre> 内恰好只有一个 <code> 子元素时同时清除 <code> 的属性。
 */
export function formatHtml(content: string): string {
  if (content === '') {
    return content;
  }
  const full = jpDocumentPattern.test(content);
  const [root, seen] = full ? jpParseDocument(content) : jpParseBodyFragment(content);
  jpRewritePre(root);
  const p = new JpPrinter(seen);
  for (const c of root.children) {
    p.node(c);
  }
  return p.sb.join('');
}

/** jpRewritePre 按文档顺序处理 document.select("pre")：先收集再改写，与 Jsoup 的 Elements 快照一致。 */
function jpRewritePre(root: JpNode): void {
  const pres: JpNode[] = [];
  const walk = (n: JpNode): void => {
    for (const c of n.children) {
      if (c.kind === jpElement) {
        if (c.norm === 'pre') {
          pres.push(c);
        }
        walk(c);
      }
    }
  };
  walk(root);
  for (const pre of pres) {
    if (pre.children.length === 1 && pre.children[0].kind === jpElement && pre.children[0].norm === 'code') {
      pre.children[0].attrs = [];
    }
    pre.name = 'div';
    pre.norm = 'div';
    pre.attrs = [];
  }
}

// ========== DOM ==========

const [jpDocument, jpElement, jpText, jpData, jpCData, jpComment, jpPI, jpDoctype] = [0, 1, 2, 3, 4, 5, 6, 7];
// jpData：script、style 等的原始文本，输出不转义；jpCData：<![CDATA[...]]>（仅外来内容里出现）；jpPI：处理指令 <?target data?>。

const jpNsHTML = 'html';
const jpNsSVG = 'svg';
const jpNsMath = 'math';

/** JpAttr 的 hasVal 为 false 对应 Jsoup 的 null 值（`<p foo>` 的 foo），输出时折叠成不带等号的形式。 */
interface JpAttr {
  key: string;
  val: string;
  hasVal: boolean;
}

class JpNode {
  parent: JpNode | null = null;
  children: JpNode[] = [];

  // 元素：name 为输出的标签名，norm 为小写名，ns 为命名空间
  name = '';
  norm = '';
  ns = '';
  attrs: JpAttr[] = [];

  // 文本、注释、数据、处理指令的内容；处理指令的 target
  data = '';
  target = '';

  // doctype：pubSys 为 "PUBLIC"/"SYSTEM"（未出现时为空）
  dtName = '';
  pubSys = '';
  publicID = '';
  systemID = '';

  quirks = false; // 仅 Document：怪异模式

  constructor(readonly kind: number) {}

  indexOf(c: JpNode): number {
    for (let i = this.children.length - 1; i >= 0; i--) {
      if (this.children[i] === c) {
        return i;
      }
    }
    return -1;
  }

  /** detach 对应 Node.remove()。 */
  detach(): void {
    if (this.parent === null) {
      return;
    }
    const p = this.parent;
    const i = p.indexOf(this);
    if (i >= 0) {
      p.children.splice(i, 1);
    }
    this.parent = null;
  }

  /** appendChild 对应 Element.appendChild：先从原父节点摘下。 */
  appendChild(c: JpNode): void {
    c.detach();
    c.parent = this;
    this.children.push(c);
  }

  /** appendChildren 对应 Element.appendChildren(list)：先复制列表，再逐个移动。 */
  appendChildren(list: JpNode[]): void {
    for (const c of list.slice()) {
      this.appendChild(c);
    }
  }

  /** before 对应 Node.before(node)：node 插到 this 之前（node 已先摘下）。 */
  before(c: JpNode): void {
    const p = this.parent as JpNode;
    c.detach();
    const i = p.indexOf(this);
    c.parent = p;
    p.children.splice(i, 0, c);
  }

  hasAttr(key: string): boolean {
    return this.attrs.some((a) => a.key === key);
  }

  /** attrOf 对应 Element.attr(key)：按 ASCII 忽略大小写取值，缺失或 null 时为空串。 */
  attrOf(key: string): string {
    for (const a of this.attrs) {
      if (jpEqualFold(a.key, key)) {
        return a.val;
      }
    }
    return '';
  }

  opts(): number {
    return jpOptions(this.norm, this.ns);
  }

  isHTML(): boolean {
    return this.ns === jpNsHTML;
  }

  isHTMLNamed(name: string): boolean {
    return this.ns === jpNsHTML && this.norm === name;
  }

  /** isDataTag 对应 tag.is(Tag.Data)：HTML 的 iframe、noembed、noframes、script、style、xmp 与 SVG 的 script。 */
  isDataTag(): boolean {
    switch (this.ns) {
      case jpNsHTML:
        return jpDataTags.has(this.norm);
      case jpNsSVG:
        return this.norm === 'script';
    }
    return false;
  }
}

function jpEqualFold(a: string, b: string): boolean {
  return a.length === b.length && jpLower(a) === jpLower(b);
}

/** jpLower 对应 Normalizer.asciiLowerCase：只折叠 A-Z。 */
function jpLower(s: string): string {
  return /[A-Z]/.test(s) ? s.replace(/[A-Z]+/g, (m) => m.toLowerCase()) : s;
}

function jpIsWS(c: string): boolean {
  return c === ' ' || c === '\t' || c === '\n' || c === '\f' || c === '\r';
}

/** jpIsBlank 对应 StringUtil.isBlank：空串或只含 HTML 空白。 */
function jpIsBlank(s: string): boolean {
  for (let i = 0; i < s.length; i++) {
    if (!jpIsWS(s.charAt(i))) {
      return false;
    }
  }
  return true;
}

// ========== 标签表 ==========

function jpSet(...names: string[]): Set<string> {
  return new Set(names);
}

const jpVoidTags = jpSet('meta', 'link', 'base', 'frame', 'img', 'br', 'wbr', 'embed', 'hr', 'input', 'keygen', 'col',
  'area', 'basefont', 'bgsound', 'param', 'source', 'track');
const jpDataTags = jpSet('iframe', 'noembed', 'noframes', 'script', 'style', 'xmp');
const jpScopeTags = jpSet('applet', 'caption', 'html', 'marquee', 'object', 'select', 'table', 'td', 'template', 'th');
const jpMathScope = jpSet('annotation-xml', 'mi', 'mn', 'mo', 'ms', 'mtext');
const jpSvgScope = jpSet('desc', 'foreignobject', 'title');
const jpListScope = jpSet('ol', 'ul');
const jpButtonScope = jpSet('button');
const jpTableScope = jpSet('html', 'table', 'template');
const jpImpliedEnd = jpSet('dd', 'dt', 'li', 'optgroup', 'option', 'p', 'rb', 'rp', 'rt', 'rtc');
const jpThorough = jpSet('caption', 'colgroup', 'dd', 'dt', 'li', 'optgroup', 'option', 'p', 'rb', 'rp', 'rt', 'rtc',
  'tbody', 'td', 'tfoot', 'th', 'thead', 'tr');
const jpSpecialTags = jpSet('address', 'applet', 'area', 'article', 'aside', 'base', 'basefont', 'bgsound', 'blockquote',
  'body', 'br', 'button', 'caption', 'center', 'col', 'colgroup', 'dd', 'details', 'dir', 'div', 'dl', 'dt', 'embed',
  'fieldset', 'figcaption', 'figure', 'footer', 'form', 'frame', 'frameset', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
  'head', 'header', 'hgroup', 'hr', 'html', 'iframe', 'img', 'input', 'keygen', 'li', 'link', 'listing', 'main',
  'marquee', 'menu', 'meta', 'nav', 'noembed', 'noframes', 'noscript', 'object', 'ol', 'p', 'param', 'plaintext',
  'pre', 'script', 'search', 'section', 'select', 'source', 'style', 'summary', 'table', 'tbody', 'td', 'template',
  'textarea', 'tfoot', 'th', 'thead', 'title', 'tr', 'track', 'ul', 'wbr', 'xmp');

// 对应 HtmlTagOptions 的位
const jpOptScope = 1 << 0;
const jpOptListScope = 1 << 1;
const jpOptButtonScope = 1 << 2;
const jpOptTableScope = 1 << 3;
const jpOptImpliedEnd = 1 << 4;
const jpOptThorough = 1 << 5;
const jpOptSpecial = 1 << 6;

function jpOptions(norm: string, ns: string): number {
  let opts = 0;
  switch (ns) {
    case jpNsHTML:
      if (jpImpliedEnd.has(norm)) {
        opts |= jpOptImpliedEnd;
      }
      if (jpThorough.has(norm)) {
        opts |= jpOptThorough;
      }
      if (jpScopeTags.has(norm)) {
        opts |= jpOptScope;
      }
      if (jpListScope.has(norm)) {
        opts |= jpOptListScope;
      }
      if (jpButtonScope.has(norm)) {
        opts |= jpOptButtonScope;
      }
      if (jpTableScope.has(norm)) {
        opts |= jpOptTableScope;
      }
      if (jpSpecialTags.has(norm)) {
        opts |= jpOptSpecial;
      }
      break;
    case jpNsMath:
      if (jpMathScope.has(norm)) {
        opts |= jpOptScope | jpOptSpecial;
      }
      break;
    case jpNsSVG:
      if (jpSvgScope.has(norm)) {
        opts |= jpOptScope | jpOptSpecial;
      }
      break;
  }
  return opts;
}

// ========== 输出（Printer，prettyPrint=false，HTML 语法，base 转义，UTF-8） ==========

class JpPrinter {
  sb: string[] = [];

  /** seen：解析中见过自闭合写法的外来标签（Jsoup 的 Tag 在一次解析内共享）。 */
  constructor(readonly seen: Set<string>) {}

  node(n: JpNode): void {
    const sb = this.sb;
    switch (n.kind) {
      case jpText:
        jpEscape(sb, n.data, false);
        break;
      case jpData:
        sb.push(n.data);
        break;
      case jpCData:
        sb.push('<![CDATA[', n.data, ']]>');
        break;
      case jpComment:
        sb.push('<!--', n.data, '-->');
        break;
      case jpPI:
        sb.push('<?', n.target, ' ', n.data, '?>');
        break;
      case jpDoctype:
        this.doctype(n);
        break;
      case jpElement:
        this.element(n);
        break;
    }
  }

  /** doctype 对应 DocumentType#outerHtmlHead：没有 PUBLIC/SYSTEM 标识时写小写 <!doctype。 */
  doctype(n: JpNode): void {
    const sb = this.sb;
    if (jpIsBlank(n.publicID) && jpIsBlank(n.systemID)) {
      sb.push('<!doctype');
    } else {
      sb.push('<!DOCTYPE');
    }
    if (!jpIsBlank(n.dtName)) {
      sb.push(' ', n.dtName);
    }
    if (!jpIsBlank(n.pubSys)) {
      sb.push(' ', n.pubSys);
    }
    if (!jpIsBlank(n.publicID)) {
      sb.push(' "', n.publicID, '"');
    }
    if (!jpIsBlank(n.systemID)) {
      const q = n.systemID.includes('"') ? "'" : '"';
      sb.push(' ', q, n.systemID, q);
    }
    sb.push('>');
  }

  element(n: JpNode): void {
    const sb = this.sb;
    sb.push('<', n.name);
    this.attributes(n.attrs);
    const isVoid = n.ns === jpNsHTML && jpVoidTags.has(n.norm);
    if (n.children.length === 0 || isVoid) {
      if (n.ns !== jpNsHTML && this.seen.has(n.ns + ':' + n.name)) {
        sb.push(' />');
      } else if (isVoid) {
        sb.push('>');
      } else {
        sb.push('></', n.name, '>');
      }
      return;
    }
    sb.push('>');
    // pre、listing、textarea 的首个换行会被解析器吞掉，保留下来的开头换行补一个
    if (n.ns === jpNsHTML && (n.norm === 'pre' || n.norm === 'listing' || n.norm === 'textarea')) {
      const f = n.children[0];
      if (f.kind === jpText || f.kind === jpCData) {
        if (f.data.startsWith('\n') || f.data.startsWith('\r')) {
          sb.push('\n');
        }
      }
    }
    for (const c of n.children) {
      this.node(c);
    }
    sb.push('</', n.name, '>');
  }

  /**
   * attributes 对应 Attributes#html：非法属性名按 [\x00-\x1f\x7f-\x9f "'/=]+ 替换成 _，
   * 替换后与已有名字（忽略大小写）重名时前面再补 _。
   */
  attributes(attrs: JpAttr[]): void {
    if (attrs.length === 0) {
      return;
    }
    let used: Set<string> | null = null;
    for (const a of attrs) {
      let valid = jpValidKey(a.key);
      if (valid !== a.key) {
        if (used === null) {
          used = new Set<string>();
          for (const b of attrs) {
            used.add(jpLower(b.key));
          }
        }
        while (used.has(jpLower(valid))) {
          valid = '_' + valid;
        }
        used.add(jpLower(valid));
      }
      this.sb.push(' ', valid);
      const collapse = !a.hasVal || ((a.val === '' || jpEqualFold(a.val, valid)) && jpBooleanAttrs.has(jpLower(valid)));
      if (!collapse) {
        this.sb.push('="');
        jpEscape(this.sb, a.val, true);
        this.sb.push('"');
      }
    }
  }
}

/** jpBooleanAttrs 对应 Attribute.booleanAttributes。 */
const jpBooleanAttrs = jpSet('allowfullscreen', 'async', 'autofocus', 'checked', 'compact', 'declare', 'default', 'defer',
  'disabled', 'formnovalidate', 'hidden', 'inert', 'ismap', 'itemscope', 'multiple', 'muted', 'nohref', 'noresize',
  'noshade', 'novalidate', 'nowrap', 'open', 'readonly', 'required', 'reversed', 'seamless', 'selected', 'sortable',
  'truespeed', 'typemustmatch');

function jpBadKeyChar(c: number): boolean {
  return c <= 0x1f || (c >= 0x7f && c <= 0x9f) || c === 0x20 || c === 0x22 || c === 0x27 || c === 0x2f || c === 0x3d;
}

/** jpValidKey 对应 Attribute.getValidKey(key, html)。 */
function jpValidKey(key: string): string {
  if (key === '') {
    return '_';
  }
  let bad = false;
  for (let i = 0; i < key.length; i++) {
    if (jpBadKeyChar(key.charCodeAt(i))) {
      bad = true;
      break;
    }
  }
  if (!bad) {
    return key;
  }
  let out = '';
  let inRun = false;
  for (let i = 0; i < key.length; i++) {
    if (jpBadKeyChar(key.charCodeAt(i))) {
      if (!inRun) {
        out += '_';
        inRun = true;
      }
      continue;
    }
    inRun = false;
    out += key.charAt(i);
  }
  return out;
}

/**
 * jpEscape 对应 Entities.escape（base 模式、UTF-8）：& < > 与 U+00A0 转义；属性里还转义 "；
 * 小于 0x20（制表、换行、回车除外）与孤立代理项写成 &#x..;。
 */
function jpEscape(sb: string[], s: string, inAttr: boolean): void {
  let start = 0;
  const n = s.length;
  for (let i = 0; i < n; i++) {
    const c = s.charCodeAt(i);
    let rep: string | null = null;
    if (c < 0x80) {
      switch (c) {
        case 0x26:
          rep = '&amp;';
          break;
        case 0x3c:
          rep = '&lt;';
          break;
        case 0x3e:
          rep = '&gt;';
          break;
        case 0x22:
          if (inAttr) {
            rep = '&quot;';
          }
          break;
        case 0x09:
        case 0x0a:
        case 0x0d:
          break;
        default:
          if (c < 0x20) {
            rep = '&#x' + c.toString(16) + ';';
          }
      }
    } else if (c === 0xa0) {
      rep = '&nbsp;';
    } else if (c >= 0xd800 && c <= 0xdfff) {
      // 高代理项后紧跟低代理项：Java 里是一个合法的补充字符，原样输出
      if (c < 0xdc00 && i + 1 < n) {
        const d = s.charCodeAt(i + 1);
        if (d >= 0xdc00 && d <= 0xdfff) {
          i++;
          continue;
        }
      }
      rep = '&#x' + c.toString(16) + ';';
    }
    if (rep !== null) {
      if (i > start) {
        sb.push(s.substring(start, i));
      }
      sb.push(rep);
      start = i + 1;
    }
  }
  if (start === 0) {
    sb.push(s);
  } else if (start < n) {
    sb.push(s.substring(start));
  }
}

/** jpCodePointString 把码点转成字符串；代理项码点得到孤立代理项码元，输出时再还原成 &#x..;。 */
function jpCodePointString(cp: number): string {
  return String.fromCodePoint(cp);
}

/** jpEntityTable 对应 Entities.codepointsForName：HTML5 实体表（与 Jsoup 的 2125 个名字一致，nGt、nLt 为手工补充的双码点实体）。 */
const jpEntityTable: Map<string, string> = (() => {
  const m = new Map<string, string>();
  for (const line of JP_ENTITY_DATA) {
    for (const item of line.split(' ')) {
      const [name, cps] = item.split(':');
      m.set(name, String.fromCodePoint(...cps.split(',').map((h) => parseInt(h, 16))));
    }
  }
  m.set('nGt', '≫⃒');
  m.set('nLt', '≪⃒');
  return m;
})();

function jpEntityCodepoints(name: string): string | null {
  return jpEntityTable.get(name) ?? null;
}

/** jpBaseEntities 对应 Jsoup 的 base 转义集（也是不带分号也能识别的 106 个传统实体）。 */
const jpBaseEntities = jpSet('AElig', 'AMP', 'Aacute', 'Acirc', 'Agrave', 'Aring', 'Atilde', 'Auml', 'COPY', 'Ccedil',
  'ETH', 'Eacute', 'Ecirc', 'Egrave', 'Euml', 'GT', 'Iacute', 'Icirc', 'Igrave', 'Iuml', 'LT', 'Ntilde', 'Oacute',
  'Ocirc', 'Ograve', 'Oslash', 'Otilde', 'Ouml', 'QUOT', 'REG', 'THORN', 'Uacute', 'Ucirc', 'Ugrave', 'Uuml', 'Yacute',
  'aacute', 'acirc', 'acute', 'aelig', 'agrave', 'amp', 'aring', 'atilde', 'auml', 'brvbar', 'ccedil', 'cedil', 'cent',
  'copy', 'curren', 'deg', 'divide', 'eacute', 'ecirc', 'egrave', 'eth', 'euml', 'frac12', 'frac14', 'frac34', 'gt',
  'iacute', 'icirc', 'iexcl', 'igrave', 'iquest', 'iuml', 'laquo', 'lt', 'macr', 'micro', 'middot', 'nbsp', 'not',
  'ntilde', 'oacute', 'ocirc', 'ograve', 'ordf', 'ordm', 'oslash', 'otilde', 'ouml', 'para', 'plusmn', 'pound', 'quot',
  'raquo', 'reg', 'sect', 'shy', 'sup1', 'sup2', 'sup3', 'szlig', 'thorn', 'times', 'uacute', 'ucirc', 'ugrave', 'uml',
  'uuml', 'yacute', 'yen', 'yuml');

/** jpFindBasePrefix 对应 Entities.findPrefix：输入的最长 base 实体名前缀。 */
function jpFindBasePrefix(input: string): string {
  for (let n = input.length; n > 0; n--) {
    const p = input.substring(0, n);
    if (jpBaseEntities.has(p)) {
      return p;
    }
  }
  return '';
}

// ========== Token ==========

const [jtDoctype, jtStart, jtEnd, jtComment, jtChar, jtEOF] = [0, 1, 2, 3, 4, 5];

/** JpBuf 对应 TokenData：has 区分「没有数据」与「空串」。 */
class JpBuf {
  has = false;
  s = '';

  reset(): void {
    this.has = false;
    this.s = '';
  }

  set(s: string): void {
    this.has = true;
    this.s = s;
  }

  appendStr(s: string): void {
    this.has = true;
    this.s += s;
  }

  appendRune(c: string): void {
    this.has = true;
    this.s += c;
  }

  appendCP(cp: number): void {
    this.has = true;
    this.s += jpCodePointString(cp);
  }

  val(): string {
    return this.s;
  }
}

function jpReplaceNul(s: string): string {
  return s.includes('\0') ? s.replaceAll('\0', '\uFFFD') : s;
}

const jpMaxAttributes = 512;

class JpToken {
  // 标签：name 为标签名（保留输入大小写），norm 为小写名
  name = new JpBuf();
  norm = '';
  selfClosing = false;
  attrs: JpAttr[] = [];
  attrList = false; // 对应 Java attributes != null
  attrName = new JpBuf();
  attrValue = new JpBuf();
  emptyAttrV = false;

  // 字符、注释（含处理指令）
  data = new JpBuf();
  hasNull = false;
  isCData = false;
  bogus = false;
  isPI = false;
  target = new JpBuf();

  // doctype
  dtName = new JpBuf();
  pubSys = '';
  pubID = new JpBuf();
  sysID = new JpBuf();
  forceQuirks = false;

  constructor(
    readonly typ: number,
    init?: { bogus?: boolean; isPI?: boolean; isCData?: boolean },
  ) {
    if (init) {
      this.bogus = init.bogus ?? false;
      this.isPI = init.isPI ?? false;
      this.isCData = init.isCData ?? false;
    }
  }

  isStartTag(): boolean {
    return this.typ === jtStart;
  }

  isEndTag(): boolean {
    return this.typ === jtEnd;
  }

  isCharacter(): boolean {
    return this.typ === jtChar;
  }

  isComment(): boolean {
    return this.typ === jtComment;
  }

  isDoctype(): boolean {
    return this.typ === jtDoctype;
  }

  isEOF(): boolean {
    return this.typ === jtEOF;
  }

  charData(): string {
    return this.data.val();
  }

  hasAttributes(): boolean {
    return this.attrList;
  }

  normalName(): string {
    return this.norm;
  }

  setName(name: string): this {
    this.name.set(name);
    this.norm = jpLower(name);
    return this;
  }

  appendTagName(s: string): void {
    this.name.appendStr(jpReplaceNul(s));
    this.norm = jpLower(this.name.val());
  }

  resetPendingAttr(): void {
    this.attrName.reset();
    this.attrValue.reset();
    this.emptyAttrV = false;
  }

  /** newAttribute 对应 Token.Tag#newAttribute：结算上一个待定属性（总数不超过 512，同名属性由建元素时去重）。 */
  newAttribute(): void {
    this.attrList = true;
    if (this.attrName.has && this.attrs.length < jpMaxAttributes) {
      const name = this.attrName.val();
      if (name !== '') {
        const a: JpAttr = { key: name, val: '', hasVal: false };
        if (this.attrValue.has) {
          a.val = this.attrValue.val();
          a.hasVal = true;
        } else if (this.emptyAttrV) {
          a.hasVal = true;
        }
        this.attrs.push(a);
      }
    }
    this.resetPendingAttr();
  }

  finaliseTag(): void {
    if (this.attrName.has) {
      this.newAttribute();
    }
  }

  hasAttrIgnoreCase(key: string): boolean {
    return this.attrs.some((a) => jpEqualFold(a.key, key));
  }

  /** attrGet 对应 Attributes.get(key)：区分大小写，null 值按空串。 */
  attrGet(key: string): string {
    for (const a of this.attrs) {
      if (a.key === key) {
        return a.val;
      }
    }
    return '';
  }

  normalizeNulls(replace: boolean): void {
    if (!this.hasNull) {
      return;
    }
    let s = this.data.val();
    s = replace ? s.replaceAll('\0', '\uFFFD') : s.replaceAll('\0', '');
    this.data.set(s);
    this.hasNull = false;
  }

  resetChar(): void {
    this.data.reset();
    this.hasNull = false;
    this.isCData = false;
  }
}

function jpStartToken(name: string): JpToken {
  return new JpToken(jtStart).setName(name);
}

function jpEndToken(name: string): JpToken {
  return new JpToken(jtEnd).setName(name);
}

// ========== Tokeniser ==========

const [
  tsData, tsDataWhitespace, tsCharRefInData, tsRcdata, tsCharRefInRcdata, tsRawtext, tsScriptData, tsPlaintext,
  tsTagOpen, tsEndTagOpen, tsTagName, tsRcdataLt, tsRcdataEndTagOpen, tsRcdataEndTagName, tsRawtextLt,
  tsRawtextEndTagOpen, tsRawtextEndTagName, tsScriptLt, tsScriptEndTagOpen, tsScriptEndTagName, tsScriptEscapeStart,
  tsScriptEscapeStartDash, tsScriptEscaped, tsScriptEscapedDash, tsScriptEscapedDashDash, tsScriptEscapedLt,
  tsScriptEscapedEndTagOpen, tsScriptEscapedEndTagName, tsScriptDoubleEscapeStart, tsScriptDoubleEscaped,
  tsScriptDoubleEscapedDash, tsScriptDoubleEscapedDashDash, tsScriptDoubleEscapedLt, tsScriptDoubleEscapeEnd,
  tsBeforeAttrName, tsAttrName, tsAfterAttrName, tsBeforeAttrValue, tsAttrValueDouble, tsAttrValueSingle,
  tsAttrValueUnquoted, tsAfterAttrValueQuoted, tsSelfClosing, tsBogusComment, tsMarkupDeclOpen, tsPIOpen, tsPITarget,
  tsAfterPITarget, tsPIData, tsPIQuestionable, tsCommentStart, tsCommentStartDash, tsComment, tsCommentEndDash,
  tsCommentEnd, tsCommentEndBang, tsDoctype, tsBeforeDoctypeName, tsDoctypeName, tsAfterDoctypeName,
  tsAfterDoctypePublicKeyword, tsBeforeDoctypePublicID, tsDoctypePublicIDDouble, tsDoctypePublicIDSingle,
  tsAfterDoctypePublicID, tsBetweenPubAndSys, tsAfterDoctypeSystemKeyword, tsBeforeDoctypeSystemID,
  tsDoctypeSystemIDDouble, tsDoctypeSystemIDSingle, tsAfterDoctypeSystemID, tsBogusDoctype, tsCdataSection,
] = Array.from({ length: 73 }, (_, i) => i);

/** 单个码元的字符串形式：CharacterReader.EOF 为 U+FFFF（输入里真有 U+FFFF 时同样被当作 EOF）。 */
const jpEOF = '\uFFFF';
const jpNUL = '\0';
const jpRepl = '\uFFFD';

/** win1252 对应 Tokeniser.win1252Extensions（0x80 起 32 项）。 */
const jpWin1252 = [
  0x20ac, 0x0081, 0x201a, 0x0192, 0x201e, 0x2026, 0x2020, 0x2021,
  0x02c6, 0x2030, 0x0160, 0x2039, 0x0152, 0x008d, 0x017d, 0x008f,
  0x0090, 0x2018, 0x2019, 0x201c, 0x201d, 0x2022, 0x2013, 0x2014,
  0x02dc, 0x2122, 0x0161, 0x203a, 0x0153, 0x009d, 0x017e, 0x0178,
];

function jpIsAlpha(c: string): boolean {
  return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
}

function jpIsDigit(c: string): boolean {
  return c >= '0' && c <= '9';
}

function jpIsHex(c: string): boolean {
  return jpIsDigit(c) || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
}

/** jpParseInt 对应 Integer.valueOf(s, base)：溢出视为无效。 */
function jpParseInt(s: string, base: number): number | null {
  let v = 0;
  for (let i = 0; i < s.length; i++) {
    const c = s.charAt(i);
    let d: number;
    if (c >= '0' && c <= '9') {
      d = c.charCodeAt(0) - 48;
    } else if (c >= 'a' && c <= 'f') {
      d = c.charCodeAt(0) - 97 + 10;
    } else {
      d = c.charCodeAt(0) - 65 + 10;
    }
    v = v * base + d;
    if (v > 0x7fffffff) {
      return null;
    }
  }
  return v;
}

function jpIsCustomEndTagNameChar(c: string): boolean {
  return c !== '<' && c !== '/' && c !== '>' && !jpIsWS(c);
}

function jpIsHTMLPITargetChar(c: string): boolean {
  return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c === '-' || c === '_';
}

const jpTagNameEnd = '\t\n\r\f /> ';
const jpAttrNameEnd = '\t\n\f\r "\'/<=>?';
const jpAttrUnquotedEnd = '\0\t\n\f\r "&\'<=>`';

class JpTokenizer {
  pos = 0;

  state = tsData;
  emitPending: JpToken | null = null;
  charPending: JpToken = new JpToken(jtChar);
  tagPending!: JpToken;
  commentPending!: JpToken;
  doctypePending!: JpToken;
  piPending!: JpToken;
  lastStartTag = '';
  hasLastStart = false;
  dataBuffer = new JpBuf();

  constructor(
    readonly input: string,
    readonly tb: JpBuilder,
  ) {}

  // ----- CharacterReader -----

  isEmpty(): boolean {
    return this.pos >= this.input.length;
  }

  cur(): string {
    if (this.pos >= this.input.length || this.pos < 0) {
      return jpEOF;
    }
    return this.input.charAt(this.pos);
  }

  consume(): string {
    const c = this.cur();
    this.pos++;
    return c;
  }

  unconsume(): void {
    this.pos--;
  }

  advance(): void {
    this.pos++;
  }

  matches(c: string): boolean {
    return !this.isEmpty() && this.input.charAt(this.pos) === c;
  }

  matchesAny(cs: string): boolean {
    return !this.isEmpty() && cs.includes(this.input.charAt(this.pos));
  }

  matchesAsciiAlpha(): boolean {
    return !this.isEmpty() && jpIsAlpha(this.input.charAt(this.pos));
  }

  matchesDigit(): boolean {
    return !this.isEmpty() && jpIsDigit(this.input.charAt(this.pos));
  }

  matchesSeq(seq: string, fold: boolean): boolean {
    let i = this.pos;
    for (let k = 0; k < seq.length; k++) {
      if (i >= this.input.length) {
        return false;
      }
      let x = this.input.charAt(i);
      let c = seq.charAt(k);
      if (x !== c) {
        if (!fold) {
          return false;
        }
        if (x >= 'A' && x <= 'Z') {
          x = x.toLowerCase();
        }
        if (c >= 'A' && c <= 'Z') {
          c = c.toLowerCase();
        }
        if (x !== c) {
          return false;
        }
      }
      i++;
    }
    return true;
  }

  matchConsume(seq: string): boolean {
    if (this.matchesSeq(seq, false)) {
      this.pos += seq.length;
      return true;
    }
    return false;
  }

  matchConsumeIgnoreCase(seq: string): boolean {
    if (this.matchesSeq(seq, true)) {
      this.pos += seq.length;
      return true;
    }
    return false;
  }

  /** consumeWhile 读取满足条件的连续字符。 */
  consumeWhile(f: (c: string) => boolean): string {
    const start = this.pos;
    let p = start;
    const n = this.input.length;
    while (p < n && f(this.input.charAt(p))) {
      p++;
    }
    return this.take(start, p);
  }

  take(start: number, p: number): string {
    this.pos = p;
    return p > start ? this.input.substring(start, p) : '';
  }

  /** consumeToAny 读到 cs 中任一字符之前。 */
  consumeToAny(cs: string): string {
    return this.consumeWhile((c) => !cs.includes(c));
  }

  consumeData(): string {
    return this.consumeToAny('&<\0');
  }

  consumeTagName(): string {
    return this.consumeWhile((c) => !jpTagNameEnd.includes(c));
  }

  consumeLetterSequence(): string {
    return this.consumeWhile(jpIsAlpha);
  }

  consumeLetterThenDigitSequence(): string {
    const start = this.pos;
    let p = start;
    const n = this.input.length;
    while (p < n && jpIsAlpha(this.input.charAt(p))) {
      p++;
    }
    while (p < n && jpIsDigit(this.input.charAt(p))) {
      p++;
    }
    return this.take(start, p);
  }

  // ----- Tokeniser 本体 -----

  transition(s: number): void {
    this.state = s;
  }

  advanceTransition(s: number): void {
    this.state = s;
    this.pos++;
  }

  /** read 对应 Tokeniser#read：返回下一个令牌；排队的标记要等已缓冲的文本先返回。 */
  read(): JpToken {
    while (this.emitPending === null) {
      this.step();
    }
    const token = this.emitPending;
    if (token !== this.charPending && this.charPending.data.has) {
      return this.charPending;
    }
    this.emitPending = null;
    return token;
  }

  /** readWhitespace 对应 Tokeniser#readWhitespace：先把前导空白单独作为一个字符令牌。 */
  readWhitespace(): JpToken {
    if (this.state === tsData && this.emitPending === null) {
      this.transition(tsDataWhitespace);
    }
    return this.read();
  }

  emitCharacters(): void {
    this.emitPending = this.charPending;
  }

  emitToken(tok: JpToken): void {
    this.emitPending = tok;
    if (tok.typ === jtStart) {
      this.lastStartTag = tok.norm;
      this.hasLastStart = true;
    }
  }

  emitStr(s: string): void {
    if (s === '') {
      return;
    }
    this.charPending.data.appendStr(s);
  }

  emitRune(c: string): void {
    this.charPending.data.appendRune(c);
    if (c === jpNUL) {
      this.charPending.hasNull = true;
    }
  }

  emitCPs(cps: number[]): void {
    if (cps[0] === 0) {
      this.charPending.hasNull = true;
    }
    for (const cp of cps) {
      this.charPending.data.appendCP(cp);
    }
  }

  emitTagPending(): void {
    this.tagPending.finaliseTag();
    this.emitToken(this.tagPending);
  }

  createTagPending(start: boolean): void {
    this.tagPending = new JpToken(start ? jtStart : jtEnd);
  }

  createCommentPending(): void {
    this.commentPending = new JpToken(jtComment);
  }

  createBogusCommentPending(): void {
    this.commentPending = new JpToken(jtComment, { bogus: true });
  }

  emitCommentPending(): void {
    this.emitToken(this.commentPending);
  }

  createDoctypePending(): void {
    this.doctypePending = new JpToken(jtDoctype);
  }

  emitDoctypePending(): void {
    this.emitToken(this.doctypePending);
  }

  createPiPending(): void {
    this.piPending = new JpToken(jtComment, { isPI: true });
  }

  emitPiPending(): void {
    this.emitToken(this.piPending);
  }

  emitEOF(): void {
    this.emitToken(new JpToken(jtEOF));
  }

  createTempBuffer(): void {
    this.dataBuffer.reset();
  }

  isCdataAllowed(): boolean {
    return this.tb.hasCurrentElement() && this.tb.currentElNs() !== jpNsHTML;
  }

  isAppropriateEndTagToken(): boolean {
    return this.hasLastStart && this.tagPending.norm === this.lastStartTag;
  }

  isAppropriateEndTagPrefix(next: string): boolean {
    if (!this.hasLastStart) {
      return false;
    }
    const cand = this.tagPending.norm;
    const n = cand.length;
    if (next >= 'A' && next <= 'Z') {
      next = next.toLowerCase();
    }
    return n < this.lastStartTag.length && this.lastStartTag.startsWith(cand) && this.lastStartTag.charAt(n) === next;
  }

  /** ignoreLeadingLf 对应 Tokeniser#ignoreLeadingLf：吞掉 pre、listing、textarea 开始标签后的第一个换行（含解码为 LF 的引用）。 */
  ignoreLeadingLf(): void {
    if (this.matches('\r') || this.matches('\n')) {
      if (this.consume() === '\r') {
        this.matchConsume('\n');
      }
    } else if (this.matches('&')) {
      const cps = this.peekCharRef();
      if (cps === null || cps.length !== 1 || cps[0] !== 10) {
        return;
      }
      this.advance();
      this.charRef('', false);
    }
  }

  /** peekCharRef 在当前 '&' 处试探字符引用，不移动位置。 */
  peekCharRef(): number[] | null {
    const saved = this.pos;
    this.pos++;
    const cps = this.charRef('', false);
    this.pos = saved;
    return cps;
  }

  isWhitespaceReference(): boolean {
    const cps = this.peekCharRef();
    if (cps === null) {
      return false;
    }
    for (const cp of cps) {
      if (cp > 0x20 || !jpIsWS(String.fromCharCode(cp))) {
        return false;
      }
    }
    return true;
  }

  /**
   * charRef 对应 Tokeniser#consumeCharacterReference：调用时 '&' 已经消费；
   * 成功返回解码出的 1 或 2 个码点，失败返回 null 并回到 '&' 之后。additional 为空串表示没有附加终止符。
   */
  charRef(additional: string, inAttribute: boolean): number[] | null {
    if (this.isEmpty()) {
      return null;
    }
    if (additional !== '' && additional === this.cur()) {
      return null;
    }
    if (this.matchesAny('\t\n\r\f <&')) {
      return null;
    }
    const mark = this.pos;
    if (this.matchConsume('#')) {
      const hex = this.matchConsumeIgnoreCase('X');
      let numRef: string;
      let base = 10;
      if (hex) {
        numRef = this.consumeWhile(jpIsHex);
        base = 16;
      } else {
        numRef = this.consumeWhile(jpIsDigit);
      }
      if (numRef === '') {
        this.pos = mark;
        return null;
      }
      this.matchConsume(';');
      let val = jpParseInt(numRef, base);
      if (val === null || val > 0x10ffff || val === 0) {
        return [0xfffd];
      }
      if (val >= 0x80 && val < 0x80 + jpWin1252.length) {
        val = jpWin1252[val - 0x80];
      }
      return [val];
    }
    let nameRef = this.consumeLetterThenDigitSequence();
    const looksLegit = this.matches(';');
    let found = jpBaseEntities.has(nameRef);
    let cps = '';
    if (!found) {
      const s = jpEntityCodepoints(nameRef);
      if (s !== null && looksLegit) {
        found = true;
        cps = s;
      }
    }
    if (!found) {
      this.pos = mark;
      if (inAttribute) {
        return null;
      }
      const prefix = jpFindBasePrefix(nameRef);
      if (prefix === '') {
        return null;
      }
      this.matchConsume(prefix);
      nameRef = prefix;
    }
    if (inAttribute && (this.matchesAsciiAlpha() || this.matchesDigit() || this.matches('='))) {
      this.pos = mark;
      return null;
    }
    this.matchConsume(';');
    if (cps === '') {
      cps = jpEntityCodepoints(nameRef) ?? '';
    }
    const out: number[] = [];
    for (const r of cps) {
      out.push(r.codePointAt(0) as number);
    }
    return out;
  }

  readCharRef(next: number): void {
    const c = this.charRef('', false);
    if (c === null) {
      this.emitRune('&');
    } else {
      this.emitCPs(c);
    }
    this.transition(next);
  }

  readRawData(adv: number): void {
    switch (this.cur()) {
      case '<':
        this.advanceTransition(adv);
        break;
      case jpNUL:
        this.advance();
        this.emitRune(jpRepl);
        break;
      case jpEOF:
        this.emitEOF();
        break;
      default:
        this.emitStr(this.consumeToAny('<\0'));
    }
  }

  readEndTag(endTagNameState: number, textState: number): void {
    if (this.matchesAsciiAlpha()) {
      this.createTagPending(false);
      this.transition(endTagNameState);
    } else {
      this.emitStr('</');
      this.transition(textState);
    }
  }

  handleDataEndTag(elseTransition: number): void {
    if (this.matchesAsciiAlpha()) {
      this.tagPending.appendTagName(this.consumeLetterSequence());
      return;
    }
    if (!this.isEmpty()) {
      const c = this.cur();
      if (jpIsCustomEndTagNameChar(c) && this.isAppropriateEndTagPrefix(c)) {
        this.advance();
        this.tagPending.appendTagName(c);
        return;
      }
    }
    if (this.isAppropriateEndTagToken() && !this.isEmpty()) {
      switch (this.cur()) {
        case '\t':
        case '\n':
        case '\r':
        case '\f':
        case ' ':
          this.advance();
          this.transition(tsBeforeAttrName);
          return;
        case '/':
          this.advance();
          this.transition(tsSelfClosing);
          return;
        case '>':
          this.advance();
          this.emitTagPending();
          this.transition(tsData);
          return;
      }
    }
    this.emitStr('</');
    this.emitStr(this.tagPending.name.val());
    this.transition(elseTransition);
  }

  handleDataDoubleEscapeTag(primary: number, fallback: number): void {
    if (this.matchesAsciiAlpha()) {
      const name = this.consumeLetterSequence();
      this.dataBuffer.appendStr(jpLower(name));
      this.emitStr(name);
      return;
    }
    const c = this.consume();
    switch (c) {
      case '\t':
      case '\n':
      case '\r':
      case '\f':
      case ' ':
      case '/':
      case '>':
        if (this.dataBuffer.val() === 'script') {
          this.transition(primary);
        } else {
          this.transition(fallback);
        }
        this.emitRune(c);
        break;
      default:
        this.unconsume();
        this.transition(fallback);
    }
  }

  /** step 执行当前状态的一次读取，对应 TokeniserState#read。 */
  step(): void {
    switch (this.state) {
      case tsData:
        switch (this.cur()) {
          case '&':
            this.advanceTransition(tsCharRefInData);
            break;
          case '<':
            this.advanceTransition(tsTagOpen);
            break;
          case jpNUL:
            this.emitRune(this.consume());
            break;
          case jpEOF:
            this.emitEOF();
            break;
          default:
            this.emitStr(this.consumeData());
        }
        break;
      case tsDataWhitespace: {
        const c = this.cur();
        if (jpIsWS(c)) {
          this.emitStr(this.consumeWhile(jpIsWS));
        } else if (c === '&' && this.isWhitespaceReference()) {
          this.advance();
          this.emitCPs(this.charRef('', false) as number[]);
        } else {
          this.transition(tsData);
          if (c !== jpNUL && this.charPending.data.has) {
            this.emitCharacters();
          }
        }
        break;
      }
      case tsCharRefInData:
        this.readCharRef(tsData);
        break;
      case tsRcdata:
        switch (this.cur()) {
          case '&':
            this.advanceTransition(tsCharRefInRcdata);
            break;
          case '<':
            this.advanceTransition(tsRcdataLt);
            break;
          case jpNUL:
            this.advance();
            this.emitRune(jpRepl);
            break;
          case jpEOF:
            this.emitEOF();
            break;
          default:
            this.emitStr(this.consumeData());
        }
        break;
      case tsCharRefInRcdata:
        this.readCharRef(tsRcdata);
        break;
      case tsRawtext:
        this.readRawData(tsRawtextLt);
        break;
      case tsScriptData:
        this.readRawData(tsScriptLt);
        break;
      case tsPlaintext:
        switch (this.cur()) {
          case jpNUL:
            this.advance();
            this.emitRune(jpRepl);
            break;
          case jpEOF:
            this.emitEOF();
            break;
          default:
            this.emitStr(this.consumeToAny('\0'));
        }
        break;
      case tsTagOpen:
        switch (this.cur()) {
          case '!':
            this.advanceTransition(tsMarkupDeclOpen);
            break;
          case '/':
            this.advanceTransition(tsEndTagOpen);
            break;
          case '?':
            this.advanceTransition(tsPIOpen);
            break;
          default:
            if (this.matchesAsciiAlpha()) {
              this.createTagPending(true);
              this.transition(tsTagName);
            } else {
              this.emitRune('<');
              this.transition(tsData);
            }
        }
        break;
      case tsEndTagOpen:
        if (this.isEmpty()) {
          this.emitStr('</');
          this.transition(tsData);
        } else if (this.matchesAsciiAlpha()) {
          this.createTagPending(false);
          this.transition(tsTagName);
        } else if (this.matches('>')) {
          this.advanceTransition(tsData);
        } else {
          this.createBogusCommentPending();
          this.transition(tsBogusComment);
        }
        break;
      case tsTagName: {
        this.tagPending.appendTagName(this.consumeTagName());
        const c = this.consume();
        switch (c) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            this.transition(tsBeforeAttrName);
            break;
          case '/':
            this.transition(tsSelfClosing);
            break;
          case '>':
            this.emitTagPending();
            this.transition(tsData);
            break;
          case jpNUL:
            this.tagPending.appendTagName('\uFFFD');
            break;
          case jpEOF:
            this.transition(tsData);
            break;
          default:
            this.tagPending.appendTagName(c);
        }
        break;
      }
      case tsRcdataLt:
        if (this.matches('/')) {
          this.advanceTransition(tsRcdataEndTagOpen);
        } else {
          this.emitRune('<');
          this.transition(tsRcdata);
        }
        break;
      case tsRcdataEndTagOpen:
        this.readEndTag(tsRcdataEndTagName, tsRcdata);
        break;
      case tsRcdataEndTagName:
        this.handleDataEndTag(tsRcdata);
        break;
      case tsRawtextLt:
        if (this.matches('/')) {
          this.advanceTransition(tsRawtextEndTagOpen);
        } else {
          this.emitRune('<');
          this.transition(tsRawtext);
        }
        break;
      case tsRawtextEndTagOpen:
        this.readEndTag(tsRawtextEndTagName, tsRawtext);
        break;
      case tsRawtextEndTagName:
        this.handleDataEndTag(tsRawtext);
        break;
      case tsScriptLt:
        switch (this.cur()) {
          case '/':
            this.advance();
            this.transition(tsScriptEndTagOpen);
            break;
          case '!':
            this.advance();
            this.emitStr('<!');
            this.transition(tsScriptEscapeStart);
            break;
          default:
            this.emitRune('<');
            this.transition(tsScriptData);
        }
        break;
      case tsScriptEndTagOpen:
        this.readEndTag(tsScriptEndTagName, tsScriptData);
        break;
      case tsScriptEndTagName:
        this.handleDataEndTag(tsScriptData);
        break;
      case tsScriptEscapeStart:
        if (this.matches('-')) {
          this.emitRune('-');
          this.advanceTransition(tsScriptEscapeStartDash);
        } else {
          this.transition(tsScriptData);
        }
        break;
      case tsScriptEscapeStartDash:
        if (this.matches('-')) {
          this.emitRune('-');
          this.advanceTransition(tsScriptEscapedDashDash);
        } else {
          this.transition(tsScriptData);
        }
        break;
      case tsScriptEscaped:
        if (this.isEmpty()) {
          this.transition(tsData);
          return;
        }
        switch (this.cur()) {
          case '-':
            this.emitRune('-');
            this.advanceTransition(tsScriptEscapedDash);
            break;
          case '<':
            this.advanceTransition(tsScriptEscapedLt);
            break;
          case jpNUL:
            this.advance();
            this.emitRune(jpRepl);
            break;
          default:
            this.emitStr(this.consumeToAny('-<\0'));
        }
        break;
      case tsScriptEscapedDash: {
        if (this.isEmpty()) {
          this.transition(tsData);
          return;
        }
        const c = this.consume();
        switch (c) {
          case '-':
            this.emitRune(c);
            this.transition(tsScriptEscapedDashDash);
            break;
          case '<':
            this.transition(tsScriptEscapedLt);
            break;
          case jpNUL:
            this.emitRune(jpRepl);
            this.transition(tsScriptEscaped);
            break;
          default:
            this.emitRune(c);
            this.transition(tsScriptEscaped);
        }
        break;
      }
      case tsScriptEscapedDashDash: {
        if (this.isEmpty()) {
          this.transition(tsData);
          return;
        }
        const c = this.consume();
        switch (c) {
          case '-':
            this.emitRune(c);
            break;
          case '<':
            this.transition(tsScriptEscapedLt);
            break;
          case '>':
            this.emitRune(c);
            this.transition(tsScriptData);
            break;
          case jpNUL:
            this.emitRune(jpRepl);
            this.transition(tsScriptEscaped);
            break;
          default:
            this.emitRune(c);
            this.transition(tsScriptEscaped);
        }
        break;
      }
      case tsScriptEscapedLt:
        if (this.matchesAsciiAlpha()) {
          this.createTempBuffer();
          this.dataBuffer.appendStr(jpLower(this.cur()));
          this.emitRune('<');
          this.emitRune(this.cur());
          this.advanceTransition(tsScriptDoubleEscapeStart);
        } else if (this.matches('/')) {
          this.advanceTransition(tsScriptEscapedEndTagOpen);
        } else {
          this.emitRune('<');
          this.transition(tsScriptEscaped);
        }
        break;
      case tsScriptEscapedEndTagOpen:
        this.readEndTag(tsScriptEscapedEndTagName, tsScriptEscaped);
        break;
      case tsScriptEscapedEndTagName:
        this.handleDataEndTag(tsScriptEscaped);
        break;
      case tsScriptDoubleEscapeStart:
        this.handleDataDoubleEscapeTag(tsScriptDoubleEscaped, tsScriptEscaped);
        break;
      case tsScriptDoubleEscaped: {
        const c = this.cur();
        switch (c) {
          case '-':
            this.emitRune(c);
            this.advanceTransition(tsScriptDoubleEscapedDash);
            break;
          case '<':
            this.emitRune(c);
            this.advanceTransition(tsScriptDoubleEscapedLt);
            break;
          case jpNUL:
            this.advance();
            this.emitRune(jpRepl);
            break;
          case jpEOF:
            this.transition(tsData);
            break;
          default:
            this.emitStr(this.consumeToAny('-<\0'));
        }
        break;
      }
      case tsScriptDoubleEscapedDash: {
        const c = this.consume();
        switch (c) {
          case '-':
            this.emitRune(c);
            this.transition(tsScriptDoubleEscapedDashDash);
            break;
          case '<':
            this.emitRune(c);
            this.transition(tsScriptDoubleEscapedLt);
            break;
          case jpNUL:
            this.emitRune(jpRepl);
            this.transition(tsScriptDoubleEscaped);
            break;
          case jpEOF:
            this.transition(tsData);
            break;
          default:
            this.emitRune(c);
            this.transition(tsScriptDoubleEscaped);
        }
        break;
      }
      case tsScriptDoubleEscapedDashDash: {
        const c = this.consume();
        switch (c) {
          case '-':
            this.emitRune(c);
            break;
          case '<':
            this.emitRune(c);
            this.transition(tsScriptDoubleEscapedLt);
            break;
          case '>':
            this.emitRune(c);
            this.transition(tsScriptData);
            break;
          case jpNUL:
            this.emitRune(jpRepl);
            this.transition(tsScriptDoubleEscaped);
            break;
          case jpEOF:
            this.transition(tsData);
            break;
          default:
            this.emitRune(c);
            this.transition(tsScriptDoubleEscaped);
        }
        break;
      }
      case tsScriptDoubleEscapedLt:
        if (this.matches('/')) {
          this.emitRune('/');
          this.createTempBuffer();
          this.advanceTransition(tsScriptDoubleEscapeEnd);
        } else {
          this.transition(tsScriptDoubleEscaped);
        }
        break;
      case tsScriptDoubleEscapeEnd:
        this.handleDataDoubleEscapeTag(tsScriptEscaped, tsScriptDoubleEscaped);
        break;
      case tsBeforeAttrName: {
        const c = this.consume();
        switch (c) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            break;
          case '/':
            this.transition(tsSelfClosing);
            break;
          case '>':
            this.emitTagPending();
            this.transition(tsData);
            break;
          case jpNUL:
            this.unconsume();
            this.tagPending.newAttribute();
            this.transition(tsAttrName);
            break;
          case jpEOF:
            this.transition(tsData);
            break;
          case '"':
          case "'":
          case '=':
            this.tagPending.newAttribute();
            this.tagPending.attrName.appendRune(c);
            this.transition(tsAttrName);
            break;
          default:
            this.tagPending.newAttribute();
            this.unconsume();
            this.transition(tsAttrName);
        }
        break;
      }
      case tsAttrName: {
        const name = this.consumeWhile((c) => !jpAttrNameEnd.includes(c));
        this.tagPending.attrName.appendStr(jpReplaceNul(name));
        const c = this.consume();
        switch (c) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            this.transition(tsAfterAttrName);
            break;
          case '/':
            this.transition(tsSelfClosing);
            break;
          case '=':
            this.transition(tsBeforeAttrValue);
            break;
          case '>':
            this.emitTagPending();
            this.transition(tsData);
            break;
          case jpEOF:
            this.transition(tsData);
            break;
          default: // " ' < ? 以及其它：并入属性名
            this.tagPending.attrName.appendRune(c);
        }
        break;
      }
      case tsAfterAttrName: {
        const c = this.consume();
        switch (c) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            break;
          case '/':
            this.transition(tsSelfClosing);
            break;
          case '=':
            this.transition(tsBeforeAttrValue);
            break;
          case '>':
            this.emitTagPending();
            this.transition(tsData);
            break;
          case jpNUL:
            this.tagPending.attrName.appendRune(jpRepl);
            this.transition(tsAttrName);
            break;
          case jpEOF:
            this.transition(tsData);
            break;
          case '"':
          case "'":
          case '<':
            this.tagPending.newAttribute();
            this.tagPending.attrName.appendRune(c);
            this.transition(tsAttrName);
            break;
          default:
            this.tagPending.newAttribute();
            this.unconsume();
            this.transition(tsAttrName);
        }
        break;
      }
      case tsBeforeAttrValue:
        switch (this.cur()) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            this.advance();
            break;
          case '"':
            this.advance();
            this.transition(tsAttrValueDouble);
            break;
          case "'":
            this.advance();
            this.transition(tsAttrValueSingle);
            break;
          case jpEOF:
            this.emitEOF();
            this.transition(tsData);
            break;
          case '>':
            this.advance();
            this.emitTagPending();
            this.transition(tsData);
            break;
          default:
            this.transition(tsAttrValueUnquoted);
        }
        break;
      case tsAttrValueDouble:
        this.quotedAttrValue('"');
        break;
      case tsAttrValueSingle:
        this.quotedAttrValue("'");
        break;
      case tsAttrValueUnquoted: {
        const v = this.consumeWhile((c) => !jpAttrUnquotedEnd.includes(c));
        if (v !== '') {
          this.tagPending.attrValue.appendStr(v);
        }
        const c = this.consume();
        switch (c) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            this.transition(tsBeforeAttrName);
            break;
          case '&': {
            const ref = this.charRef('>', true);
            if (ref !== null) {
              this.appendAttrCPs(ref);
            } else {
              this.tagPending.attrValue.appendRune('&');
            }
            break;
          }
          case '>':
            this.emitTagPending();
            this.transition(tsData);
            break;
          case jpNUL:
            this.tagPending.attrValue.appendRune(jpRepl);
            break;
          case jpEOF:
            this.transition(tsData);
            break;
          default:
            this.tagPending.attrValue.appendRune(c);
        }
        break;
      }
      case tsAfterAttrValueQuoted:
        switch (this.consume()) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            this.transition(tsBeforeAttrName);
            break;
          case '/':
            this.transition(tsSelfClosing);
            break;
          case '>':
            this.emitTagPending();
            this.transition(tsData);
            break;
          case jpEOF:
            this.transition(tsData);
            break;
          default:
            this.unconsume();
            this.transition(tsBeforeAttrName);
        }
        break;
      case tsSelfClosing:
        switch (this.consume()) {
          case '>':
            this.tagPending.selfClosing = true;
            this.emitTagPending();
            this.transition(tsData);
            break;
          case jpEOF:
            this.transition(tsData);
            break;
          default:
            this.unconsume();
            this.transition(tsBeforeAttrName);
        }
        break;
      case tsBogusComment: {
        this.commentPending.data.appendStr(this.consumeToAny('>\0'));
        if (this.cur() === jpNUL) {
          this.advance();
          this.commentPending.data.appendRune(jpRepl);
          return;
        }
        const next = this.cur();
        if (next === '>' || next === jpEOF) {
          this.consume();
          this.emitCommentPending();
          this.transition(tsData);
        }
        break;
      }
      case tsMarkupDeclOpen:
        if (this.matchConsume('--')) {
          this.createCommentPending();
          this.transition(tsCommentStart);
        } else if (this.matchConsumeIgnoreCase('DOCTYPE')) {
          this.transition(tsDoctype);
        } else if (this.matchConsume('[CDATA[')) {
          if (this.isCdataAllowed()) {
            this.createTempBuffer();
            this.transition(tsCdataSection);
          } else {
            this.createBogusCommentPending();
            this.commentPending.data.appendStr('[CDATA[');
            this.transition(tsBogusComment);
          }
        } else {
          this.createBogusCommentPending();
          this.transition(tsBogusComment);
        }
        break;
      case tsPIOpen:
        if (this.matchesAsciiAlpha() || this.matches('_')) {
          this.createPiPending();
          this.transition(tsPITarget);
        } else if (this.isEmpty()) {
          this.emitEOF();
        } else {
          this.createBogusCommentPending();
          this.commentPending.data.appendRune('?');
          this.transition(tsBogusComment);
        }
        break;
      case tsPITarget: {
        const c = this.cur();
        if (jpIsWS(c) || c === '?' || c === '>') {
          const target = this.piPending.target.val();
          if (jpEqualFold(target, 'xml') || jpEqualFold(target, 'xml-stylesheet')) {
            this.createBogusCommentPending();
            this.commentPending.data.appendStr('?' + target);
            this.transition(tsBogusComment);
          } else {
            this.transition(tsAfterPITarget);
          }
        } else if (this.isEmpty()) {
          this.emitEOF();
        } else if (jpIsHTMLPITargetChar(c)) {
          this.piPending.target.appendRune(this.consume());
        } else {
          this.createBogusCommentPending();
          this.commentPending.data.appendStr('?' + this.piPending.target.val());
          this.transition(tsBogusComment);
        }
        break;
      }
      case tsAfterPITarget:
        if (jpIsWS(this.cur())) {
          this.advance();
        } else {
          this.transition(tsPIData);
        }
        break;
      case tsPIData: {
        const c = this.cur();
        if (c === '?') {
          this.advance();
          this.transition(tsPIQuestionable);
        } else if (c === '>') {
          this.advance();
          this.transition(tsData);
          this.emitPiPending();
        } else if (this.isEmpty()) {
          this.emitEOF();
        } else {
          this.piPending.data.appendRune(this.consume());
        }
        break;
      }
      case tsPIQuestionable:
        if (this.matches('>')) {
          this.advance();
          this.transition(tsData);
          this.emitPiPending();
        } else if (this.isEmpty()) {
          this.emitEOF();
        } else {
          this.piPending.data.appendRune('?');
          this.transition(tsPIData);
        }
        break;
      case tsCommentStart: {
        const c = this.consume();
        switch (c) {
          case '-':
            this.transition(tsCommentStartDash);
            break;
          case jpNUL:
            this.commentPending.data.appendRune(jpRepl);
            this.transition(tsComment);
            break;
          case '>':
            this.emitCommentPending();
            this.transition(tsData);
            break;
          case jpEOF:
            this.emitCommentPending();
            this.transition(tsData);
            break;
          default:
            this.unconsume();
            this.transition(tsComment);
        }
        break;
      }
      case tsCommentStartDash:
        switch (this.cur()) {
          case '-':
            this.advance();
            this.transition(tsCommentEnd);
            break;
          case '>':
            this.advance();
            this.emitCommentPending();
            this.transition(tsData);
            break;
          case jpEOF:
            this.emitCommentPending();
            this.transition(tsData);
            break;
          default:
            this.commentPending.data.appendRune('-');
            this.transition(tsComment);
        }
        break;
      case tsComment:
        switch (this.cur()) {
          case '-':
            this.advanceTransition(tsCommentEndDash);
            break;
          case jpNUL:
            this.advance();
            this.commentPending.data.appendRune(jpRepl);
            break;
          case jpEOF:
            this.emitCommentPending();
            this.transition(tsData);
            break;
          default:
            this.commentPending.data.appendStr(this.consumeToAny('-\0'));
        }
        break;
      case tsCommentEndDash: {
        const c = this.consume();
        switch (c) {
          case '-':
            this.transition(tsCommentEnd);
            break;
          case jpNUL:
            this.commentPending.data.appendStr('-\uFFFD');
            this.transition(tsComment);
            break;
          case jpEOF:
            this.emitCommentPending();
            this.transition(tsData);
            break;
          default:
            this.commentPending.data.appendStr('-');
            this.commentPending.data.appendRune(c);
            this.transition(tsComment);
        }
        break;
      }
      case tsCommentEnd: {
        const c = this.consume();
        switch (c) {
          case '>':
            this.emitCommentPending();
            this.transition(tsData);
            break;
          case jpNUL:
            this.commentPending.data.appendStr('--\uFFFD');
            this.transition(tsComment);
            break;
          case '!':
            this.transition(tsCommentEndBang);
            break;
          case '-':
            this.commentPending.data.appendRune('-');
            break;
          case jpEOF:
            this.emitCommentPending();
            this.transition(tsData);
            break;
          default:
            this.commentPending.data.appendStr('--');
            this.commentPending.data.appendRune(c);
            this.transition(tsComment);
        }
        break;
      }
      case tsCommentEndBang: {
        const c = this.consume();
        switch (c) {
          case '-':
            this.commentPending.data.appendStr('--!');
            this.transition(tsCommentEndDash);
            break;
          case '>':
            this.emitCommentPending();
            this.transition(tsData);
            break;
          case jpNUL:
            this.commentPending.data.appendStr('--!\uFFFD');
            this.transition(tsComment);
            break;
          case jpEOF:
            this.emitCommentPending();
            this.transition(tsData);
            break;
          default:
            this.commentPending.data.appendStr('--!');
            this.commentPending.data.appendRune(c);
            this.transition(tsComment);
        }
        break;
      }
      default:
        this.stepDoctype();
    }
  }

  /** quotedAttrValue 对应 AttributeValue_doubleQuoted / singleQuoted。 */
  quotedAttrValue(quote: string): void {
    const v = this.consumeToAny(jpNUL + '&' + quote);
    if (v !== '') {
      this.tagPending.attrValue.appendStr(v);
    } else {
      this.tagPending.emptyAttrV = true;
    }
    const c = this.consume();
    switch (c) {
      case quote:
        this.transition(tsAfterAttrValueQuoted);
        break;
      case '&': {
        const ref = this.charRef(quote, true);
        if (ref !== null) {
          this.appendAttrCPs(ref);
        } else {
          this.tagPending.attrValue.appendRune('&');
        }
        break;
      }
      case jpNUL:
        this.tagPending.attrValue.appendRune(jpRepl);
        break;
      case jpEOF:
        this.transition(tsData);
        break;
      default:
        this.tagPending.attrValue.appendRune(c);
    }
  }

  appendAttrCPs(cps: number[]): void {
    for (const cp of cps) {
      this.tagPending.attrValue.appendCP(cp);
    }
  }

  stepDoctype(): void {
    const d = this.doctypePending;
    const quirk = (): void => {
      d.forceQuirks = true;
      this.emitDoctypePending();
      this.transition(tsData);
    };
    switch (this.state) {
      case tsDoctype:
        switch (this.cur()) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            this.advanceTransition(tsBeforeDoctypeName);
            break;
          case jpEOF:
            this.createDoctypePending();
            this.doctypePending.forceQuirks = true;
            this.emitDoctypePending();
            this.transition(tsData);
            break;
          default:
            this.transition(tsBeforeDoctypeName);
        }
        break;
      case tsBeforeDoctypeName: {
        if (this.matchesAsciiAlpha()) {
          this.createDoctypePending();
          this.transition(tsDoctypeName);
          return;
        }
        const c = this.cur();
        switch (c) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            this.advance();
            break;
          case jpNUL:
            this.createDoctypePending();
            this.doctypePending.dtName.appendRune(jpRepl);
            this.advanceTransition(tsDoctypeName);
            break;
          case '>':
            this.createDoctypePending();
            this.doctypePending.forceQuirks = true;
            this.advance();
            this.emitDoctypePending();
            this.transition(tsData);
            break;
          case jpEOF:
            this.createDoctypePending();
            this.doctypePending.forceQuirks = true;
            this.emitDoctypePending();
            this.transition(tsData);
            break;
          default:
            this.createDoctypePending();
            this.doctypePending.dtName.appendRune(c);
            this.advanceTransition(tsDoctypeName);
        }
        break;
      }
      case tsDoctypeName: {
        if (this.matchesAsciiAlpha()) {
          d.dtName.appendStr(this.consumeLetterSequence());
          return;
        }
        const c = this.consume();
        switch (c) {
          case '>':
            this.emitDoctypePending();
            this.transition(tsData);
            break;
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            this.transition(tsAfterDoctypeName);
            break;
          case jpNUL:
            d.dtName.appendRune(jpRepl);
            break;
          case jpEOF:
            quirk();
            break;
          default:
            d.dtName.appendRune(c);
        }
        break;
      }
      case tsAfterDoctypeName:
        if (this.isEmpty()) {
          quirk();
        } else if (this.matchesAny('\t\n\r\f ')) {
          this.advance();
        } else if (this.matches('>')) {
          this.emitDoctypePending();
          this.advanceTransition(tsData);
        } else if (this.matchConsumeIgnoreCase('PUBLIC')) {
          d.pubSys = 'PUBLIC';
          this.transition(tsAfterDoctypePublicKeyword);
        } else if (this.matchConsumeIgnoreCase('SYSTEM')) {
          d.pubSys = 'SYSTEM';
          this.transition(tsAfterDoctypeSystemKeyword);
        } else {
          d.forceQuirks = true;
          this.transition(tsBogusDoctype);
        }
        break;
      case tsAfterDoctypePublicKeyword:
        switch (this.consume()) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            this.transition(tsBeforeDoctypePublicID);
            break;
          case '"':
            this.transition(tsDoctypePublicIDDouble);
            break;
          case "'":
            this.transition(tsDoctypePublicIDSingle);
            break;
          case '>':
          case jpEOF:
            quirk();
            break;
          default:
            this.unconsume();
            d.forceQuirks = true;
            this.transition(tsBogusDoctype);
        }
        break;
      case tsBeforeDoctypePublicID:
        switch (this.consume()) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            break;
          case '"':
            this.transition(tsDoctypePublicIDDouble);
            break;
          case "'":
            this.transition(tsDoctypePublicIDSingle);
            break;
          case '>':
          case jpEOF:
            quirk();
            break;
          default:
            this.unconsume();
            d.forceQuirks = true;
            this.transition(tsBogusDoctype);
        }
        break;
      case tsDoctypePublicIDDouble:
        this.doctypeID(d.pubID, '"', tsAfterDoctypePublicID);
        break;
      case tsDoctypePublicIDSingle:
        this.doctypeID(d.pubID, "'", tsAfterDoctypePublicID);
        break;
      case tsAfterDoctypePublicID:
        switch (this.consume()) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            this.transition(tsBetweenPubAndSys);
            break;
          case '>':
            this.emitDoctypePending();
            this.transition(tsData);
            break;
          case '"':
            this.transition(tsDoctypeSystemIDDouble);
            break;
          case "'":
            this.transition(tsDoctypeSystemIDSingle);
            break;
          case jpEOF:
            quirk();
            break;
          default:
            this.unconsume();
            d.forceQuirks = true;
            this.transition(tsBogusDoctype);
        }
        break;
      case tsBetweenPubAndSys:
        switch (this.consume()) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            break;
          case '>':
            this.emitDoctypePending();
            this.transition(tsData);
            break;
          case '"':
            this.transition(tsDoctypeSystemIDDouble);
            break;
          case "'":
            this.transition(tsDoctypeSystemIDSingle);
            break;
          case jpEOF:
            quirk();
            break;
          default: // 含 '['
            this.unconsume();
            d.forceQuirks = true;
            this.transition(tsBogusDoctype);
        }
        break;
      case tsAfterDoctypeSystemKeyword:
        switch (this.consume()) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            this.transition(tsBeforeDoctypeSystemID);
            break;
          case '>':
          case jpEOF:
            quirk();
            break;
          case '"':
            this.transition(tsDoctypeSystemIDDouble);
            break;
          case "'":
            this.transition(tsDoctypeSystemIDSingle);
            break;
          default:
            this.unconsume();
            d.forceQuirks = true;
            this.transition(tsBogusDoctype);
        }
        break;
      case tsBeforeDoctypeSystemID:
        switch (this.consume()) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            break;
          case '"':
            this.transition(tsDoctypeSystemIDDouble);
            break;
          case "'":
            this.transition(tsDoctypeSystemIDSingle);
            break;
          case '>':
          case jpEOF:
            quirk();
            break;
          default:
            this.unconsume();
            d.forceQuirks = true;
            this.transition(tsBogusDoctype);
        }
        break;
      case tsDoctypeSystemIDDouble:
        this.doctypeID(d.sysID, '"', tsAfterDoctypeSystemID);
        break;
      case tsDoctypeSystemIDSingle:
        this.doctypeID(d.sysID, "'", tsAfterDoctypeSystemID);
        break;
      case tsAfterDoctypeSystemID:
        switch (this.consume()) {
          case '\t':
          case '\n':
          case '\r':
          case '\f':
          case ' ':
            break;
          case '>':
            this.emitDoctypePending();
            this.transition(tsData);
            break;
          case jpEOF:
            quirk();
            break;
          default: // 含 '['：不强制怪异模式
            this.unconsume();
            this.transition(tsBogusDoctype);
        }
        break;
      case tsBogusDoctype:
        switch (this.cur()) {
          case '>':
            this.advance();
            this.emitDoctypePending();
            this.transition(tsData);
            break;
          case jpEOF:
            this.emitDoctypePending();
            this.transition(tsData);
            break;
          default:
            this.advance();
        }
        break;
      case tsCdataSection:
        this.dataBuffer.appendStr(this.consumeToAny(']\0'));
        if (this.cur() === jpNUL) {
          this.dataBuffer.appendRune(this.consume());
          return;
        }
        if (this.matchConsume(']]>') || this.isEmpty()) {
          const tok = new JpToken(jtChar, { isCData: true });
          const s = this.dataBuffer.val();
          tok.data.set(s);
          tok.hasNull = s.includes('\0');
          this.emitToken(tok);
          this.transition(tsData);
        } else if (this.matches(']')) {
          this.dataBuffer.appendRune(this.consume());
        }
        break;
    }
  }

  /** doctypeID 对应 DoctypePublicIdentifier_*、DoctypeSystemIdentifier_* 四个引号状态。 */
  doctypeID(id: JpBuf, quote: string, after: number): void {
    const c = this.consume();
    switch (c) {
      case quote:
        this.transition(after);
        break;
      case jpNUL:
        id.appendRune(jpRepl);
        break;
      case '>':
      case jpEOF:
        this.doctypePending.forceQuirks = true;
        this.emitDoctypePending();
        this.transition(tsData);
        break;
      default:
        id.appendRune(c);
    }
  }
}

// ========== HtmlTreeBuilder ==========

const [
  stInitial, stBeforeHtml, stBeforeHead, stInHead, stAfterHead, stInBody, stText, stInTable, stInTableText, stInCaption,
  stInColumnGroup, stInTableBody, stInRow, stInCell, stInTemplate, stAfterBody, stInFrameset, stAfterFrameset,
  stAfterAfterBody, stAfterAfterFrameset, stForeign,
] = Array.from({ length: 21 }, (_, i) => i);

const jpMaxFormattingElements = 512; // 含标记
const jpMaxUsedFormattingElements = 12;
const jpMaxDepth = 512; // Parser 默认最大嵌套深度

const jpRcdataTags = jpSet('title', 'textarea');

interface JpNoscript {
  boundary: JpNode;
  savedForm: JpNode | null;
}

/** 构造一个带初始字段的节点。 */
function jpMakeNode(kind: number, init: Partial<Omit<JpNode, 'kind'>> = {}): JpNode {
  return Object.assign(new JpNode(kind), init);
}

const jpHeadings = jpSet('h1', 'h2', 'h3', 'h4', 'h5', 'h6');

/** jpSvgTags、jpSvgAttrs 对应 ForeignNames：SVG 标签与属性的大小写还原。 */
const jpSvgTags = ['altGlyph', 'altGlyphDef', 'altGlyphItem', 'animateColor', 'animateMotion',
  'animateTransform', 'clipPath', 'feBlend', 'feColorMatrix', 'feComponentTransfer',
  'feComposite', 'feConvolveMatrix', 'feDiffuseLighting', 'feDisplacementMap', 'feDistantLight',
  'feDropShadow', 'feFlood', 'feFuncA', 'feFuncB', 'feFuncG', 'feFuncR',
  'feGaussianBlur', 'feImage', 'feMerge', 'feMergeNode', 'feMorphology',
  'feOffset', 'fePointLight', 'feSpecularLighting', 'feSpotLight', 'feTile',
  'feTurbulence', 'foreignObject', 'glyphRef', 'linearGradient', 'radialGradient', 'textPath'];

const jpSvgAttrs = ['attributeName', 'attributeType', 'baseFrequency', 'baseProfile', 'calcMode',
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

function jpForeignTagName(name: string, ns: string): string {
  if (ns === jpNsSVG) {
    for (const s of jpSvgTags) {
      if (jpEqualFold(s, name)) {
        return s;
      }
    }
  }
  return jpLower(name);
}

function jpForeignAttrName(key: string, ns: string): string {
  if (ns === jpNsSVG) {
    for (const s of jpSvgAttrs) {
      if (jpEqualFold(s, key)) {
        return s;
      }
    }
  } else if (ns === jpNsMath && jpEqualFold(key, 'definitionURL')) {
    return 'definitionURL';
  }
  return jpLower(key);
}

function jpInsertAdopted(n: JpNode, parent: JpNode, before: JpNode | null): void {
  if (n.parent !== null) {
    n.detach();
  }
  if (n.parent !== null || (before !== null && before.parent !== parent)) {
    return;
  }
  if (parent.kind === jpDocument && jpChildElementCount(parent) !== 0) {
    return;
  }
  for (let a: JpNode | null = parent; a !== null; a = a.parent) {
    if (a === n) {
      return;
    }
  }
  if (before === null) {
    parent.appendChild(n);
  } else {
    before.before(n);
  }
}

function jpChildElementCount(n: JpNode): number {
  let c = 0;
  for (const ch of n.children) {
    if (ch.kind === jpElement) {
      c++;
    }
  }
  return c;
}

function jpIsMathmlTextIntegration(el: JpNode): boolean {
  return el.ns === jpNsMath && (el.norm === 'mi' || el.norm === 'mn' || el.norm === 'mo' || el.norm === 'ms' || el.norm === 'mtext');
}

function jpIsHTMLIntegration(el: JpNode): boolean {
  if (el.ns === jpNsMath && el.norm === 'annotation-xml') {
    const enc = jpLower(el.attrOf('encoding'));
    if (enc === 'text/html' || enc === 'application/xhtml+xml') {
      return true;
    }
  }
  return el.ns === jpNsSVG && (el.name === 'desc' || el.name === 'foreignObject' || el.name === 'title');
}

function jpFindBody(n: JpNode): JpNode | null {
  for (const c of n.children) {
    if (c.kind !== jpElement) {
      continue;
    }
    if (c.norm === 'body') {
      return c;
    }
    const r = jpFindBody(c);
    if (r !== null) {
      return r;
    }
  }
  return null;
}

function jpSameAttrs(a: JpAttr[], b: JpAttr[]): boolean {
  if (a.length !== b.length) {
    return false;
  }
  for (const x of a) {
    let here = 0;
    let there = 0;
    for (const y of a) {
      if (x.key === y.key && x.hasVal === y.hasVal && x.val === y.val) {
        here++;
      }
    }
    for (const y of b) {
      if (x.key === y.key && x.hasVal === y.hasVal && x.val === y.val) {
        there++;
      }
    }
    if (here !== there) {
      return false;
    }
  }
  return true;
}

/** jpTextState：HTML 的 title、textarea 为 RCDATA，数据标签与 SVG 的 script 为 RAWTEXT；否则返回 null。 */
function jpTextState(norm: string, ns: string): number | null {
  if (ns === jpNsHTML) {
    if (jpRcdataTags.has(norm)) {
      return tsRcdata;
    }
    if (jpDataTags.has(norm)) {
      return tsRawtext;
    }
  } else if (ns === jpNsSVG && norm === 'script') {
    return tsRawtext;
  }
  return null;
}

/** jpMergeAttributes 对应 HtmlTreeBuilderState#mergeAttributes：html、body 重复开始标签的属性并入已有元素（用未规范化的原始属性名）。 */
function jpMergeAttributes(src: JpToken, dest: JpNode): void {
  if (!src.hasAttributes()) {
    return;
  }
  for (const a of src.attrs) {
    if (dest.attrs.length >= jpMaxAttributes) {
      break;
    }
    if (!dest.hasAttr(a.key)) {
      // Attributes.put(Attribute) 以 getValue()（null 变为 ""）写入，无参数属性在这里变成 attr=""
      dest.attrs.push({ key: a.key, val: a.val, hasVal: true });
    }
  }
}

const jpBeforeHtmlToHead = jpSet('body', 'br', 'head', 'html');
const jpInHeadEmpty = jpSet('base', 'basefont', 'bgsound', 'link');
const jpInHeadEnd = jpSet('body', 'br', 'html');
const jpAfterHeadBody = jpSet('body', 'br', 'html');
const jpInBodyStartToHead = jpSet('base', 'basefont', 'bgsound', 'link', 'meta', 'noframes', 'script', 'style', 'template', 'title');
const jpInBodyStartPClosers = jpSet('address', 'article', 'aside', 'blockquote', 'center', 'details', 'dialog', 'dir', 'div', 'dl',
  'fieldset', 'figcaption', 'figure', 'footer', 'header', 'hgroup', 'main', 'menu', 'nav', 'ol', 'p', 'search',
  'section', 'summary', 'ul');
const jpLiBreakers = jpSet('address', 'div', 'p');
const jpDdDt = jpSet('dd', 'dt');
const jpApplets = jpSet('applet', 'marquee', 'object');
const jpMediaTags = jpSet('param', 'source', 'track');
const jpInBodyStartDrop = jpSet('caption', 'col', 'colgroup', 'frame', 'head', 'tbody', 'td', 'tfoot', 'th', 'thead', 'tr');
const jpInBodyEndClosers = jpSet('address', 'article', 'aside', 'blockquote', 'button', 'center', 'details', 'dialog', 'dir',
  'div', 'dl', 'fieldset', 'figcaption', 'figure', 'footer', 'header', 'hgroup', 'listing', 'main', 'menu', 'nav',
  'ol', 'pre', 'search', 'section', 'select', 'summary', 'ul');
const jpAdoptionFormatters = jpSet('a', 'b', 'big', 'code', 'em', 'font', 'i', 'nobr', 's', 'small', 'strike', 'strong', 'tt', 'u');
const jpTableToBody = jpSet('tbody', 'tfoot', 'thead');
const jpTableAddBody = jpSet('td', 'th', 'tr');
const jpTableToHead = jpSet('script', 'style', 'template');
const jpCellNames = jpSet('td', 'th');
const jpCellBody = jpSet('body', 'caption', 'col', 'colgroup', 'html');
const jpCellTable = jpSet('table', 'tbody', 'tfoot', 'thead', 'tr');
const jpCellCol = jpSet('caption', 'col', 'colgroup', 'tbody', 'td', 'tfoot', 'th', 'thead', 'tr');
const jpTableEndErr = jpSet('body', 'caption', 'col', 'colgroup', 'html', 'tbody', 'td', 'tfoot', 'th', 'thead', 'tr');
const jpTableFoster = jpSet('table', 'tbody', 'tfoot', 'thead', 'tr');
const jpTableBodyExit = jpSet('caption', 'col', 'colgroup', 'tbody', 'tfoot', 'thead');
const jpTableBodyEndIgnore = jpSet('body', 'caption', 'col', 'colgroup', 'html', 'td', 'th', 'tr');
const jpRowMissing = jpSet('caption', 'col', 'colgroup', 'tbody', 'tfoot', 'thead', 'tr');
const jpRowIgnore = jpSet('body', 'caption', 'col', 'colgroup', 'html', 'td', 'th');
const jpTableEndIgnore = jpSet('tbody', 'tfoot', 'thead');
const jpCaptionIgnore = jpSet('body', 'col', 'colgroup', 'html', 'tbody', 'td', 'tfoot', 'th', 'thead', 'tr');
const jpTemplateToHead = jpSet('base', 'basefont', 'bgsound', 'link', 'meta', 'noframes', 'script', 'style', 'template', 'title');
const jpTemplateToTable = jpSet('caption', 'colgroup', 'tbody', 'tfoot', 'thead');
const jpForeignToHTML = jpSet('b', 'big', 'blockquote', 'body', 'br', 'center', 'code', 'dd', 'div', 'dl', 'dt', 'em',
  'embed', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'head', 'hr', 'i', 'img', 'li', 'listing', 'menu', 'meta', 'nobr',
  'ol', 'p', 'pre', 'ruby', 's', 'small', 'span', 'strike', 'strong', 'sub', 'sup', 'table', 'tt', 'u', 'ul', 'var');

function jpIsWhitespaceToken(t: JpToken): boolean {
  return t.isCharacter() && jpIsBlank(t.charData());
}

class JpBuilder {
  tk: JpTokenizer;
  doc: JpNode = new JpNode(jpDocument);

  stack: JpNode[] = [];
  state = stInitial;
  origState = stInitial;
  headEl: JpNode | null = null;
  formEl: JpNode | null = null;
  contextEl: JpNode | null = null;
  fragRoot: JpNode | null = null;
  formatting: (JpNode | null)[] = []; // null 为作用域标记
  tmplModes: number[] = [];
  noscript: JpNoscript | null = null;
  pending: JpToken[] = []; // 表格里暂存的字符令牌

  framesetOk = true;
  fosterInserts = false;
  fragmentParsing = false;

  /** 见过自闭合写法的外来标签（Jsoup 的 Tag 在一次解析内共享）。 */
  seen = new Set<string>();

  constructor(input: string) {
    this.tk = new JpTokenizer(input, this);
  }

  run(): void {
    for (;;) {
      const tok = this.readToken();
      this.process(tok);
      if (tok === this.tk.charPending) {
        tok.resetChar();
      }
      if (tok.typ === jtEOF) {
        return;
      }
    }
  }

  /** readToken 对应 HtmlTreeBuilder#readToken：在逐字符处理空白的插入模式里，先把前导空白单独读出来。 */
  readToken(): JpToken {
    if (this.noscript === null && this.useCurrentOrForeignInsert(this.tk.charPending)) {
      switch (this.state) {
        case stInitial:
        case stBeforeHtml:
        case stBeforeHead:
        case stInHead:
        case stAfterHead:
        case stInColumnGroup:
        case stAfterBody:
        case stAfterAfterBody:
        case stAfterAfterFrameset:
          return this.tk.readWhitespace();
      }
    }
    return this.tk.read();
  }

  process(t: JpToken): boolean {
    if (this.noscript !== null && this.state !== stText) {
      return this.processNoscriptToken(t);
    }
    if (this.useCurrentOrForeignInsert(t)) {
      return this.processState(this.state, t);
    }
    return this.processState(stForeign, t);
  }

  processIn(t: JpToken, st: number): boolean {
    return this.processState(st, t);
  }

  transition(s: number): void {
    this.state = s;
  }

  markInsertionMode(): void {
    this.origState = this.state;
  }

  processStartTag(name: string): boolean {
    return this.process(jpStartToken(name));
  }

  processEndTag(name: string): boolean {
    return this.process(jpEndToken(name));
  }

  // ----- 栈 -----

  hasCurrentElement(): boolean {
    return this.stack.length > 0;
  }

  currentElement(): JpNode {
    return this.stack[this.stack.length - 1];
  }

  currentElOrDoc(): JpNode {
    return this.stack.length > 0 ? this.currentElement() : this.doc;
  }

  push(el: JpNode): void {
    this.stack.push(el);
  }

  pop(): JpNode {
    return this.stack.pop() as JpNode;
  }

  currentElementIs(name: string): boolean {
    return this.currentElementIsNS(name, jpNsHTML);
  }

  currentElementIsNS(name: string, ns: string): boolean {
    if (!this.hasCurrentElement()) {
      return false;
    }
    const c = this.currentElement();
    return c.norm === name && c.ns === ns;
  }

  adjustedCurrentElement(): JpNode {
    if (this.fragmentParsing && this.stack.length === 1 && this.contextEl !== null) {
      return this.contextEl;
    }
    return this.currentElement();
  }

  currentElNs(): string {
    return this.adjustedCurrentElement().ns;
  }

  getFromStack(name: string): JpNode | null {
    for (let i = this.stack.length - 1; i >= 0; i--) {
      if (this.stack[i].isHTMLNamed(name)) {
        return this.stack[i];
      }
    }
    return null;
  }

  onStack(name: string): boolean {
    return this.getFromStack(name) !== null;
  }

  onStackEl(el: JpNode): boolean {
    return this.stack.includes(el);
  }

  removeFromStack(el: JpNode): boolean {
    for (let i = this.stack.length - 1; i >= 0; i--) {
      if (this.stack[i] === el) {
        this.stack.splice(i, 1);
        return true;
      }
    }
    return false;
  }

  popStackToClose(name: string): JpNode | null {
    for (let i = this.stack.length - 1; i >= 0; i--) {
      const el = this.pop();
      if (el.isHTMLNamed(name)) {
        return el;
      }
    }
    return null;
  }

  popStackToCloseAnyNamespace(name: string): void {
    for (let i = this.stack.length - 1; i >= 0; i--) {
      if (this.pop().norm === name) {
        return;
      }
    }
  }

  popStackToCloseSet(names: Set<string>): void {
    for (let i = this.stack.length - 1; i >= 0; i--) {
      const el = this.pop();
      if (el.isHTML() && names.has(el.norm)) {
        break;
      }
    }
  }

  clearStackToContext(...names: string[]): void {
    for (let i = this.stack.length - 1; i >= 0; i--) {
      const next = this.stack[i];
      if (next.isHTML()) {
        const stop = next.norm === 'html' || names.includes(next.norm);
        if (stop) {
          break;
        }
      }
      this.pop();
    }
  }

  clearStackToTableContext(): void {
    this.clearStackToContext('table', 'template');
  }

  clearStackToTableBodyContext(): void {
    this.clearStackToContext('tbody', 'tfoot', 'thead', 'template');
  }

  clearStackToTableRowContext(): void {
    this.clearStackToContext('tr', 'template');
  }

  insertOnStackAfter(after: JpNode, node: JpNode): void {
    let i = -1;
    for (let j = this.stack.length - 1; j >= 0; j--) {
      if (this.stack[j] === after) {
        i = j;
        break;
      }
    }
    if (i === -1) {
      this.stack.push(node);
      return;
    }
    this.stack.splice(i + 1, 0, node);
  }

  // ----- 作用域 -----

  inSpecificScope(target: string, boundary: number): boolean {
    for (let i = this.stack.length - 1; i >= 0; i--) {
      const el = this.stack[i];
      if (el.isHTMLNamed(target)) {
        return true;
      }
      if ((el.opts() & boundary) !== 0) {
        return false;
      }
    }
    return false;
  }

  hasHeadingInScope(): boolean {
    for (let i = this.stack.length - 1; i >= 0; i--) {
      const el = this.stack[i];
      if (el.isHTML() && jpHeadings.has(el.norm)) {
        return true;
      }
      if ((el.opts() & jpOptScope) !== 0) {
        return false;
      }
    }
    return false;
  }

  inScope(name: string): boolean {
    return this.inSpecificScope(name, jpOptScope);
  }

  inScopeEl(target: JpNode): boolean {
    for (let i = this.stack.length - 1; i >= 0; i--) {
      const el = this.stack[i];
      if (el === target) {
        return true;
      }
      if ((el.opts() & jpOptScope) !== 0) {
        return false;
      }
    }
    return false;
  }

  inListItemScope(name: string): boolean {
    return this.inSpecificScope(name, jpOptScope | jpOptListScope);
  }

  inButtonScope(name: string): boolean {
    return this.inSpecificScope(name, jpOptScope | jpOptButtonScope);
  }

  inTableScope(name: string): boolean {
    return this.inSpecificScope(name, jpOptTableScope);
  }

  // ----- 隐含结束标签 -----

  generateImpliedEndTagsExcept(exclude: string): void {
    while (this.hasCurrentElement() && (this.currentElement().opts() & jpOptImpliedEnd) !== 0) {
      if (exclude !== '' && this.currentElementIs(exclude)) {
        break;
      }
      this.pop();
    }
  }

  generateImpliedEndTags(): void {
    this.generateImpliedEndTagsThorough(false);
  }

  generateImpliedEndTagsThorough(thorough: boolean): void {
    const opt = thorough ? jpOptThorough : jpOptImpliedEnd;
    while (this.hasCurrentElement() && (this.currentElement().opts() & opt) !== 0) {
      this.pop();
    }
  }

  closeElement(name: string): void {
    this.generateImpliedEndTagsExcept(name);
    this.popStackToClose(name);
  }

  isSpecial(el: JpNode): boolean {
    return (el.opts() & jpOptSpecial) !== 0;
  }

  // ----- 元素与节点的创建、插入 -----

  /** createElementFor 对应 HtmlTreeBuilder#createElementFor：规范化属性名并按首个胜出去重。 */
  createElementFor(start: JpToken, ns: string): JpNode {
    const el = jpMakeNode(jpElement, { ns });
    if (ns === jpNsHTML) {
      el.name = start.norm;
      el.norm = start.norm;
    } else {
      el.name = start.name.val();
      el.norm = start.norm;
    }
    if (start.attrs.length > 0) {
      const out: JpAttr[] = [];
      for (const orig of start.attrs) {
        const key = ns === jpNsHTML ? jpLower(orig.key) : jpForeignAttrName(orig.key, ns);
        if (!out.some((b) => jpEqualFold(key, b.key))) {
          out.push({ key, val: orig.val, hasVal: orig.hasVal });
        }
      }
      el.attrs = out;
    }
    return el;
  }

  doInsertElement(el: JpNode): void {
    // enforceStackDepthLimit：达到最大深度时先弹出最深的元素
    while (this.stack.length >= jpMaxDepth) {
      const trimmed = this.pop();
      this.onStackPrunedForDepth(trimmed);
    }
    this.insertNode(el, this.currentElOrDoc());
    this.push(el);
  }

  onStackPrunedForDepth(el: JpNode): void {
    if (el === this.headEl) {
      this.headEl = null;
    }
    if (el === this.formEl) {
      this.formEl = null;
    }
    this.removeFromActiveFormattingElements(el);
    if (el.norm === 'template') {
      this.clearFormattingElementsToLastMarker();
      if (this.tmplModes.length > 0) {
        this.popTemplateMode();
      }
      this.resetInsertionMode();
    } else if (this.noscript !== null && el === this.noscript.boundary) {
      this.restoreNoscriptState();
    }
  }

  markSeenSelfClose(el: JpNode): void {
    if (el.ns !== jpNsHTML) {
      this.seen.add(el.ns + ':' + el.name);
    }
  }

  insertElementFor(start: JpToken): JpNode {
    const el = this.createElementFor(start, jpNsHTML);
    this.doInsertElement(el);
    if (start.selfClosing) {
      this.markSeenSelfClose(el);
    }
    if (jpVoidTags.has(el.norm)) {
      this.pop();
    }
    return el;
  }

  insertForeignElementFor(start: JpToken, ns: string): JpNode {
    start.setName(jpForeignTagName(start.name.val(), ns));
    const el = this.createElementFor(start, ns);
    this.doInsertElement(el);
    if (start.selfClosing) {
      this.markSeenSelfClose(el);
      this.pop();
    }
    return el;
  }

  insertEmptyElementFor(start: JpToken): JpNode {
    const el = this.createElementFor(start, jpNsHTML);
    this.doInsertElement(el);
    this.pop();
    return el;
  }

  insertFormElement(start: JpToken, onStack: boolean): JpNode {
    const el = this.createElementFor(start, jpNsHTML);
    if (!this.isParsingTemplateContents()) {
      this.formEl = el;
    }
    this.doInsertElement(el);
    if (!onStack) {
      this.pop();
    }
    return el;
  }

  /** insertionTarget：解析器内部的 html 根只用于树构建，片段内容属于 context 副本。 */
  insertionTarget(target: JpNode): JpNode {
    if (target === this.fragRoot && this.contextEl !== null) {
      return this.contextEl;
    }
    return target;
  }

  insertNode(n: JpNode, target: JpNode): void {
    if (this.fosterInserts && target.isHTML() && jpTableFoster.has(target.norm)) {
      this.insertInFosterParent(n);
    } else {
      this.insertionTarget(target).appendChild(n);
    }
  }

  insertInFosterParent(n: JpNode): void {
    for (let pos = this.stack.length - 1; pos >= 0; pos--) {
      const el = this.stack[pos];
      if (el.isHTMLNamed('template')) {
        el.appendChild(n);
        return;
      }
      if (el.isHTMLNamed('table')) {
        if (el.parent !== null) {
          el.before(n);
        } else {
          this.insertionTarget(this.stack[pos - 1]).appendChild(n);
        }
        return;
      }
    }
    this.insertionTarget(this.stack[0]).appendChild(n);
  }

  /** insertAdopted 把节点移到 adoption agency 的插入位置。 */
  insertAdopted(n: JpNode, target: JpNode): void {
    if (this.fosterInserts && target.isHTML() && jpTableFoster.has(target.norm)) {
      for (let pos = this.stack.length - 1; pos >= 0; pos--) {
        const el = this.stack[pos];
        if (el.isHTMLNamed('template')) {
          jpInsertAdopted(n, el, null);
          return;
        }
        if (el.isHTMLNamed('table')) {
          if (el.parent !== null) {
            jpInsertAdopted(n, el.parent, el);
          } else {
            jpInsertAdopted(n, this.insertionTarget(this.stack[pos - 1]), null);
          }
          return;
        }
      }
      target = this.stack[0];
    }
    jpInsertAdopted(n, this.insertionTarget(target), null);
  }

  insertCommentNode(t: JpToken): void {
    this.insertCommentNodeTo(t, this.currentElOrDoc());
  }

  insertCommentNodeTo(t: JpToken, target: JpNode): void {
    const n = t.isPI
      ? jpMakeNode(jpPI, { target: t.target.val(), data: t.data.val() })
      : jpMakeNode(jpComment, { data: t.data.val() });
    this.insertionTarget(target).appendChild(n);
  }

  insertCharacterNode(t: JpToken): void {
    this.insertCharacterNodeR(t, false);
  }

  insertCharacterNodeR(t: JpToken, replace: boolean): void {
    t.normalizeNulls(replace);
    if (t.data.val() === '') {
      return;
    }
    const target = this.currentElOrDoc();
    const n = this.createCharacterNode(t, this.insertionTarget(target));
    this.insertNode(n, target);
  }

  insertCharacterToElement(t: JpToken, el: JpNode): void {
    const target = this.insertionTarget(el);
    const n = this.createCharacterNode(t, target);
    target.appendChild(n);
  }

  createCharacterNode(t: JpToken, target: JpNode): JpNode {
    const data = t.data.val();
    if (t.isCData) {
      return jpMakeNode(jpCData, { data });
    }
    if (target.isDataTag()) {
      return jpMakeNode(jpData, { data });
    }
    return jpMakeNode(jpText, { data });
  }

  // ----- 前景/外来内容分派 -----

  useCurrentOrForeignInsert(t: JpToken): boolean {
    if (this.stack.length === 0) {
      return true;
    }
    const el = this.adjustedCurrentElement();
    if (el.ns === jpNsHTML) {
      return true;
    }
    if (jpIsMathmlTextIntegration(el)) {
      if (t.isStartTag() && t.norm !== 'mglyph' && t.norm !== 'malignmark') {
        return true;
      }
      if (t.isCharacter()) {
        return true;
      }
    }
    if (el.ns === jpNsMath && el.norm === 'annotation-xml' && t.isStartTag() && t.norm === 'svg') {
      return true;
    }
    if (jpIsHTMLIntegration(el) && (t.isStartTag() || t.isCharacter())) {
      return true;
    }
    return t.isEOF();
  }

  // ----- 重置插入模式 -----

  resetInsertionMode(): boolean {
    const orig = this.state;
    if (this.stack.length === 0) {
      this.transition(stInBody);
    }
    for (let pos = this.stack.length - 1; pos >= 0; pos--) {
      const last = pos === 0;
      let node: JpNode | null = this.stack[pos];
      if (last && this.fragmentParsing) {
        node = this.contextEl;
      }
      let name = '';
      if (node !== null && node.isHTML()) {
        name = node.norm;
      }
      switch (name) {
        case 'td':
        case 'th':
          if (!last) {
            this.transition(stInCell);
            return this.state !== orig;
          }
          break;
        case 'tr':
          this.transition(stInRow);
          return this.state !== orig;
        case 'tbody':
        case 'thead':
        case 'tfoot':
          this.transition(stInTableBody);
          return this.state !== orig;
        case 'caption':
          this.transition(stInCaption);
          return this.state !== orig;
        case 'colgroup':
          this.transition(stInColumnGroup);
          return this.state !== orig;
        case 'table':
          this.transition(stInTable);
          return this.state !== orig;
        case 'template':
          this.transition(this.currentTemplateMode());
          return this.state !== orig;
        case 'head':
          if (!last) {
            this.transition(stInHead);
            return this.state !== orig;
          }
          break;
        case 'body':
          this.transition(stInBody);
          return this.state !== orig;
        case 'frameset':
          this.transition(stInFrameset);
          return this.state !== orig;
        case 'html':
          if (this.headEl === null) {
            this.transition(stBeforeHead);
          } else {
            this.transition(stAfterHead);
          }
          return this.state !== orig;
      }
      if (last) {
        this.transition(stInBody);
        break;
      }
    }
    return this.state !== orig;
  }

  /** resetBody 对应 HtmlTreeBuilder#resetBody：AfterBody 之后又来内容时，把 body 放回栈并回到 InBody。 */
  resetBody(): void {
    if (!this.onStack('body')) {
      const b = jpFindBody(this.doc);
      if (b !== null) {
        this.push(b);
      }
    }
    this.transition(stInBody);
  }

  isFragmentParsing(): boolean {
    return this.fragmentParsing;
  }

  fragmentContextIs(name: string): boolean {
    return this.fragmentParsing && this.contextEl !== null && this.contextEl.isHTMLNamed(name);
  }

  isParsingTemplateContents(): boolean {
    return this.onStack('template') || this.fragmentContextIs('template');
  }

  // ----- 活动格式化元素 -----

  lastFormattingElement(): JpNode | null {
    const n = this.formatting.length;
    return n > 0 ? this.formatting[n - 1] : null;
  }

  removeLastFormattingElement(): JpNode | null {
    if (this.formatting.length === 0) {
      return null;
    }
    return this.formatting.pop() ?? null;
  }

  addFormattingElement(pos: number, el: JpNode | null): void {
    this.formatting.splice(pos, 0, el);
    if (this.formatting.length > jpMaxFormattingElements) {
      this.formatting.shift();
    }
  }

  pushActiveFormattingElements(node: JpNode): void {
    this.checkActiveFormattingElements(node);
    this.addFormattingElement(this.formatting.length, node);
  }

  insertMarkerToFormattingElements(): void {
    this.addFormattingElement(this.formatting.length, null);
  }

  indexInFormatting(el: JpNode | null): number {
    return this.formatting.indexOf(el);
  }

  replaceFormattingElement(out: JpNode, node: JpNode, bookmark: JpNode): void {
    const pos = this.indexInFormatting(bookmark);
    if (pos === -1) {
      this.removeFromActiveFormattingElements(out);
      this.addFormattingElement(this.formatting.length, node);
    } else if (bookmark === out) {
      this.formatting[pos] = node;
    } else {
      this.removeFromActiveFormattingElements(out);
      this.addFormattingElement(this.indexInFormatting(bookmark) + 1, node);
    }
  }

  /** checkActiveFormattingElements 对应 Noah's Ark 子句：同名同属性的格式化元素最多留三个。 */
  checkActiveFormattingElements(node: JpNode): void {
    let numSeen = 0;
    const size = this.formatting.length - 1;
    const ceil = Math.max(size - jpMaxUsedFormattingElements, 0);
    for (let pos = size; pos >= ceil; pos--) {
      const el = this.formatting[pos];
      if (el === null) {
        break;
      }
      if (node.norm === el.norm && jpSameAttrs(node.attrs, el.attrs)) {
        numSeen++;
      }
      if (numSeen === 3) {
        this.formatting.splice(pos, 1);
        break;
      }
    }
  }

  recreateElement(src: JpNode): JpNode {
    const el = jpMakeNode(jpElement, { name: src.name, norm: src.norm, ns: src.ns });
    el.attrs = src.attrs.map((a) => ({ ...a }));
    return el;
  }

  reconstructFormattingElements(): void {
    const last = this.lastFormattingElement();
    if (last === null || this.onStackEl(last)) {
      return;
    }
    let entry: JpNode | null = last;
    const size = this.formatting.length;
    const ceil = Math.max(size - jpMaxUsedFormattingElements, 0);
    let pos = size - 1;
    let skip = false;
    for (;;) {
      if (pos === ceil) {
        skip = true;
        break;
      }
      pos--;
      entry = this.formatting[pos];
      if (entry === null || this.onStackEl(entry)) {
        break;
      }
    }
    for (;;) {
      if (!skip) {
        pos++;
        entry = this.formatting[pos];
      }
      skip = false;
      const newEl = this.recreateElement(entry as JpNode);
      this.doInsertElement(newEl);
      this.formatting[pos] = newEl;
      if (pos === size - 1) {
        break;
      }
    }
  }

  clearFormattingElementsToLastMarker(): void {
    while (this.formatting.length > 0) {
      if (this.removeLastFormattingElement() === null) {
        break;
      }
    }
  }

  removeFromActiveFormattingElements(el: JpNode): void {
    for (let pos = this.formatting.length - 1; pos >= 0; pos--) {
      if (this.formatting[pos] === el) {
        this.formatting.splice(pos, 1);
        break;
      }
    }
  }

  isInActiveFormattingElements(el: JpNode): boolean {
    return this.indexInFormatting(el) >= 0;
  }

  getActiveFormattingElement(name: string): JpNode | null {
    for (let pos = this.formatting.length - 1; pos >= 0; pos--) {
      const next = this.formatting[pos];
      if (next === null) {
        break;
      }
      if (next.norm === name) {
        return next;
      }
    }
    return null;
  }

  replaceActiveFormattingElement(out: JpNode, node: JpNode): void {
    for (let i = this.formatting.length - 1; i >= 0; i--) {
      if (this.formatting[i] === out) {
        this.formatting[i] = node;
        return;
      }
    }
  }

  // ----- 模板插入模式 -----

  pushTemplateMode(s: number): void {
    this.tmplModes.push(s);
  }

  popTemplateMode(): void {
    this.tmplModes.pop();
  }

  currentTemplateMode(): number {
    return this.tmplModes[this.tmplModes.length - 1];
  }

  // ----- noscript：作为普通标记解析的「岛」 -----

  startNoscript(start: JpToken): void {
    const boundary = this.insertElementFor(start);
    this.enterNoscript(boundary);
  }

  enterNoscript(boundary: JpNode): void {
    this.noscript = { boundary, savedForm: this.formEl };
    this.formEl = null;
  }

  restoreNoscriptState(): void {
    this.formEl = (this.noscript as JpNoscript).savedForm;
    this.noscript = null;
  }

  inNoscriptScope(name: string): boolean {
    if (this.noscript === null) {
      return false;
    }
    for (let pos = this.stack.length - 1; pos >= 0; pos--) {
      const el = this.stack[pos];
      if (el === this.noscript.boundary) {
        return false;
      }
      if (el.norm === name) {
        return true;
      }
    }
    return false;
  }

  endNoscript(): void {
    const ns = this.noscript as JpNoscript;
    let boundary = -1;
    for (let pos = this.stack.length - 1; pos >= 0; pos--) {
      if (this.stack[pos] === ns.boundary) {
        boundary = pos;
        break;
      }
    }
    if (boundary === -1) {
      this.restoreNoscriptState();
      return;
    }
    while (this.stack.length > boundary) {
      this.pop();
    }
    this.restoreNoscriptState();
  }

  processNoscriptToken(t: JpToken): boolean {
    switch (t.typ) {
      case jtStart:
        return this.insertNoscriptStartTag(t);
      case jtEnd:
        return this.closeNoscriptEndTag(t);
      case jtComment:
        this.insertCommentNode(t);
        return true;
      case jtChar:
        this.insertCharacterNode(t);
        if (!jpIsBlank(t.charData())) {
          this.framesetOk = false;
        }
        return true;
      case jtDoctype:
        return false;
      default: // EOF
        this.endNoscript();
        return this.process(t);
    }
  }

  insertNoscriptStartTag(start: JpToken): boolean {
    const textState = jpTextState(start.norm, jpNsHTML);
    const el = this.insertElementFor(start);
    if (textState !== null) {
      if (start.selfClosing) {
        if (this.currentElement() === el) {
          this.pop();
        }
      } else {
        this.tk.transition(textState);
        this.markInsertionMode();
        this.transition(stText);
      }
    }
    this.framesetOk = false;
    return true;
  }

  closeNoscriptEndTag(end: JpToken): boolean {
    const name = end.norm;
    if (name === 'noscript' && (this.noscript as JpNoscript).boundary !== this.fragRoot) {
      this.endNoscript();
      return true;
    }
    if (!this.inNoscriptScope(name)) {
      return false;
    }
    this.popStackToClose(name);
    return true;
  }

  /** processWithFosterInserts 对应 HtmlTreeBuilder#processWithFosterInserts：用 InBody 规则处理并开启 foster parenting。 */
  processWithFosterInserts(t: JpToken): void {
    const prev = this.fosterInserts;
    this.fosterInserts = true;
    this.processState(stInBody, t);
    this.fosterInserts = prev;
  }

  handleTextState(start: JpToken, st: number | null): void {
    if (st !== null) {
      this.tk.transition(st);
    }
    this.markInsertionMode();
    this.transition(stText);
    this.insertElementFor(start);
  }

  // ========== HtmlTreeBuilderState ==========

  processState(st: number, t: JpToken): boolean {
    switch (st) {
      case stInitial:
        return this.sInitial(t);
      case stBeforeHtml:
        return this.sBeforeHtml(t);
      case stBeforeHead:
        return this.sBeforeHead(t);
      case stInHead:
        return this.sInHead(t);
      case stAfterHead:
        return this.sAfterHead(t);
      case stInBody:
        return this.sInBody(t);
      case stText:
        return this.sText(t);
      case stInTable:
        return this.sInTable(t);
      case stInTableText:
        return this.sInTableText(t);
      case stInCaption:
        return this.sInCaption(t);
      case stInColumnGroup:
        return this.sInColumnGroup(t);
      case stInTableBody:
        return this.sInTableBody(t);
      case stInRow:
        return this.sInRow(t);
      case stInCell:
        return this.sInCell(t);
      case stInTemplate:
        return this.sInTemplate(t);
      case stAfterBody:
        return this.sAfterBody(t);
      case stInFrameset:
        return this.sInFrameset(t);
      case stAfterFrameset:
        return this.sAfterFrameset(t);
      case stAfterAfterBody:
        return this.sAfterAfterBody(t);
      case stAfterAfterFrameset:
        return this.sAfterAfterFrameset(t);
      default:
        return this.sForeign(t);
    }
  }

  sInitial(t: JpToken): boolean {
    if (jpIsWhitespaceToken(t)) {
      return true;
    } else if (t.isComment()) {
      this.insertCommentNode(t);
    } else if (t.isDoctype()) {
      const name = jpLower(t.dtName.val());
      const n = jpMakeNode(jpDoctype, { dtName: name, pubSys: t.pubSys, publicID: t.pubID.val(), systemID: t.sysID.val() });
      this.doc.appendChild(n);
      if (t.forceQuirks || name !== 'html' || jpEqualFold(n.publicID, 'HTML')) {
        this.doc.quirks = true;
      }
      this.transition(stBeforeHtml);
    } else {
      this.doc.quirks = true;
      this.transition(stBeforeHtml);
      return this.process(t);
    }
    return true;
  }

  sBeforeHtml(t: JpToken): boolean {
    const anythingElse = (): boolean => {
      this.processStartTag('html');
      this.transition(stBeforeHead);
      return this.process(t);
    };
    if (t.isDoctype()) {
      return false;
    } else if (t.isComment()) {
      this.insertCommentNode(t);
    } else if (jpIsWhitespaceToken(t)) {
      this.insertCharacterNode(t); // 超出规范：保留空白
    } else if (t.isStartTag() && t.norm === 'html') {
      this.insertElementFor(t);
      this.transition(stBeforeHead);
    } else if (t.isEndTag() && jpBeforeHtmlToHead.has(t.norm)) {
      return anythingElse();
    } else if (t.isEndTag()) {
      return false;
    } else {
      return anythingElse();
    }
    return true;
  }

  sBeforeHead(t: JpToken): boolean {
    if (jpIsWhitespaceToken(t)) {
      this.insertCharacterNode(t); // 超出规范：保留空白
    } else if (t.isComment()) {
      this.insertCommentNode(t);
    } else if (t.isDoctype()) {
      return false;
    } else if (t.isStartTag() && t.norm === 'html') {
      return this.processState(stInBody, t);
    } else if (t.isStartTag() && t.norm === 'head') {
      const head = this.insertElementFor(t);
      this.headEl = head;
      this.transition(stInHead);
    } else if (t.isEndTag() && jpBeforeHtmlToHead.has(t.norm)) {
      this.processStartTag('head');
      return this.process(t);
    } else if (t.isEndTag()) {
      return false;
    } else {
      this.processStartTag('head');
      return this.process(t);
    }
    return true;
  }

  sInHead(t: JpToken): boolean {
    const anythingElse = (): boolean => {
      this.processEndTag('head');
      return this.process(t);
    };
    if (jpIsWhitespaceToken(t)) {
      this.insertCharacterNode(t); // 超出规范：保留空白
      return true;
    }
    switch (t.typ) {
      case jtComment:
        this.insertCommentNode(t);
        break;
      case jtDoctype:
        return false;
      case jtStart: {
        const name = t.norm;
        if (name === 'html') {
          return this.processState(stInBody, t);
        } else if (jpInHeadEmpty.has(name) || name === 'meta') {
          this.insertEmptyElementFor(t);
        } else if (name === 'title') {
          this.handleTextState(t, jpTextState(name, jpNsHTML));
        } else if (name === 'noframes' || name === 'style') {
          this.handleTextState(t, jpTextState(name, jpNsHTML));
        } else if (name === 'noscript') {
          this.startNoscript(t);
        } else if (name === 'script') {
          this.handleTextState(t, tsScriptData);
        } else if (name === 'head') {
          return false;
        } else if (name === 'template') {
          this.insertElementFor(t);
          this.insertMarkerToFormattingElements();
          this.framesetOk = false;
          this.transition(stInTemplate);
          this.pushTemplateMode(stInTemplate);
        } else {
          return anythingElse();
        }
        break;
      }
      case jtEnd: {
        const name = t.norm;
        if (name === 'head') {
          this.pop();
          this.transition(stAfterHead);
        } else if (jpInHeadEnd.has(name)) {
          return anythingElse();
        } else if (name === 'template') {
          if (this.onStack(name)) {
            this.generateImpliedEndTagsThorough(true);
            this.popStackToClose(name);
            this.clearFormattingElementsToLastMarker();
            this.popTemplateMode();
            this.resetInsertionMode();
          }
        } else {
          return false;
        }
        break;
      }
      default:
        return anythingElse();
    }
    return true;
  }

  sAfterHead(t: JpToken): boolean {
    const anythingElse = (): boolean => {
      this.processStartTag('body');
      this.framesetOk = true;
      return this.process(t);
    };
    if (jpIsWhitespaceToken(t)) {
      this.insertCharacterNode(t);
    } else if (t.isComment()) {
      this.insertCommentNode(t);
    } else if (t.isDoctype()) {
      // 忽略
    } else if (t.isStartTag()) {
      const name = t.norm;
      if (name === 'html') {
        return this.processState(stInBody, t);
      } else if (name === 'body') {
        this.insertElementFor(t);
        this.framesetOk = false;
        this.transition(stInBody);
      } else if (name === 'frameset') {
        this.insertElementFor(t);
        this.transition(stInFrameset);
      } else if (jpInBodyStartToHead.has(name)) {
        const head = this.headEl;
        if (head !== null) {
          this.push(head);
        }
        this.processState(stInHead, t);
        if (head !== null) {
          this.removeFromStack(head);
        }
      } else if (name === 'head') {
        return false;
      } else {
        anythingElse();
      }
    } else if (t.isEndTag()) {
      const name = t.norm;
      if (jpAfterHeadBody.has(name)) {
        anythingElse();
      } else if (name === 'template') {
        this.processState(stInHead, t);
      } else {
        return false;
      }
    } else {
      anythingElse();
    }
    return true;
  }

  sInBody(t: JpToken): boolean {
    switch (t.typ) {
      case jtChar: {
        t.normalizeNulls(false);
        if (t.data.val() === '') {
          break;
        }
        const disable = this.framesetOk && !jpIsWhitespaceToken(t);
        this.reconstructFormattingElements();
        this.insertCharacterNode(t);
        if (disable) {
          this.framesetOk = false;
        }
        break;
      }
      case jtComment:
        this.insertCommentNode(t);
        break;
      case jtDoctype:
        return false;
      case jtStart:
        return this.inBodyStartTag(t);
      case jtEnd:
        return this.inBodyEndTag(t);
      case jtEOF:
        if (this.tmplModes.length > 0) {
          return this.processState(stInTemplate, t);
        }
        break;
    }
    return true;
  }

  inBodyStartTag(t: JpToken): boolean {
    const name = t.norm;
    switch (name) {
      case 'a': {
        if (this.getActiveFormattingElement('a') !== null) {
          this.processEndTag('a');
          const remaining = this.getFromStack('a');
          if (remaining !== null) {
            this.removeFromActiveFormattingElements(remaining);
            this.removeFromStack(remaining);
          }
        }
        this.reconstructFormattingElements();
        const el = this.insertElementFor(t);
        this.pushActiveFormattingElements(el);
        break;
      }
      case 'span':
        this.reconstructFormattingElements();
        this.insertElementFor(t);
        break;
      case 'li':
        this.framesetOk = false;
        for (let i = this.stack.length - 1; i > 0; i--) {
          const el = this.stack[i];
          if (el.norm === 'li') {
            this.processEndTag('li');
            break;
          }
          if (this.isSpecial(el) && !jpLiBreakers.has(el.norm)) {
            break;
          }
        }
        if (this.inButtonScope('p')) {
          this.processEndTag('p');
        }
        this.insertElementFor(t);
        break;
      case 'html':
        if (this.onStack('template')) {
          return false;
        }
        if (this.stack.length > 0) {
          jpMergeAttributes(t, this.stack[0]);
        }
        break;
      case 'body': {
        if (this.stack.length < 2 || !this.stack[1].isHTMLNamed('body') || this.onStack('template')) {
          return false;
        }
        this.framesetOk = false;
        const body = this.getFromStack('body');
        if (body !== null) {
          jpMergeAttributes(t, body);
        }
        break;
      }
      case 'frameset': {
        if (this.stack.length < 2 || !this.stack[1].isHTMLNamed('body')) {
          return false;
        }
        if (!this.framesetOk) {
          return false;
        }
        const second = this.stack[1];
        if (second.parent !== null) {
          second.detach();
        }
        this.stack.length = 1;
        this.insertElementFor(t);
        this.transition(stInFrameset);
        break;
      }
      case 'form':
        if (this.formEl !== null && !this.isParsingTemplateContents()) {
          return false;
        }
        if (this.inButtonScope('p')) {
          this.closeElement('p');
        }
        this.insertFormElement(t, true);
        break;
      case 'plaintext':
        if (this.inButtonScope('p')) {
          this.processEndTag('p');
        }
        this.insertElementFor(t);
        this.tk.transition(tsPlaintext);
        break;
      case 'button':
        if (this.inButtonScope('button')) {
          this.processEndTag('button');
          this.process(t);
        } else {
          this.reconstructFormattingElements();
          this.insertElementFor(t);
          this.framesetOk = false;
        }
        break;
      case 'nobr': {
        this.reconstructFormattingElements();
        if (this.inScope('nobr')) {
          this.processEndTag('nobr');
          this.reconstructFormattingElements();
        }
        const el = this.insertElementFor(t);
        this.pushActiveFormattingElements(el);
        break;
      }
      case 'table':
        if (!this.doc.quirks && this.inButtonScope('p')) {
          this.processEndTag('p');
        }
        this.insertElementFor(t);
        this.framesetOk = false;
        this.transition(stInTable);
        break;
      case 'input': {
        if (this.fragmentContextIs('select')) {
          return false;
        }
        if (this.inScope('select')) {
          this.popStackToClose('select');
        }
        this.reconstructFormattingElements();
        const el = this.insertEmptyElementFor(t);
        if (!jpEqualFold(el.attrOf('type'), 'hidden')) {
          this.framesetOk = false;
        }
        break;
      }
      case 'hr':
        if (this.inButtonScope('p')) {
          this.processEndTag('p');
        }
        if (this.inScope('select')) {
          this.generateImpliedEndTags();
        }
        this.insertEmptyElementFor(t);
        this.framesetOk = false;
        break;
      case 'image':
        // Jsoup 用 getFromStack("svg") 只查 HTML 命名空间，SVG 里的 svg 查不到，所以总是改成 img
        return this.process(t.setName('img'));
      case 'textarea':
        this.tk.ignoreLeadingLf();
        this.framesetOk = false;
        this.handleTextState(t, jpTextState(name, jpNsHTML));
        break;
      case 'xmp':
        if (this.inButtonScope('p')) {
          this.processEndTag('p');
        }
        this.reconstructFormattingElements();
        this.framesetOk = false;
        this.handleTextState(t, jpTextState(name, jpNsHTML));
        break;
      case 'iframe':
        this.framesetOk = false;
        this.handleTextState(t, jpTextState(name, jpNsHTML));
        break;
      case 'noembed':
        this.handleTextState(t, jpTextState(name, jpNsHTML));
        break;
      case 'noscript':
        this.reconstructFormattingElements();
        this.startNoscript(t);
        break;
      case 'select':
        if (this.fragmentContextIs('select')) {
          return false;
        }
        if (this.inScope('select')) {
          this.popStackToClose('select');
          break;
        }
        this.reconstructFormattingElements();
        this.insertElementFor(t);
        this.framesetOk = false;
        break;
      case 'math':
        this.reconstructFormattingElements();
        this.insertForeignElementFor(t, jpNsMath);
        break;
      case 'svg':
        this.reconstructFormattingElements();
        this.insertForeignElementFor(t, jpNsSVG);
        break;
      case 'h1':
      case 'h2':
      case 'h3':
      case 'h4':
      case 'h5':
      case 'h6':
        if (this.inButtonScope('p')) {
          this.processEndTag('p');
        }
        if (this.hasCurrentElement() && jpHeadings.has(this.currentElement().norm)) {
          this.pop();
        }
        this.insertElementFor(t);
        break;
      case 'pre':
      case 'listing':
        if (this.inButtonScope('p')) {
          this.processEndTag('p');
        }
        this.insertElementFor(t);
        this.tk.ignoreLeadingLf();
        this.framesetOk = false;
        break;
      case 'dd':
      case 'dt': {
        this.framesetOk = false;
        const bottom = this.stack.length - 1;
        const upper = bottom >= 24 ? bottom - 24 : 0;
        for (let i = bottom; i >= upper; i--) {
          const el = this.stack[i];
          if (jpDdDt.has(el.norm)) {
            this.processEndTag(el.norm);
            break;
          }
          if (this.isSpecial(el) && !jpLiBreakers.has(el.norm)) {
            break;
          }
        }
        if (this.inButtonScope('p')) {
          this.processEndTag('p');
        }
        this.insertElementFor(t);
        break;
      }
      case 'option':
        if (this.inScope('select')) {
          this.generateImpliedEndTagsExcept('optgroup');
        } else if (this.currentElementIs('option')) {
          this.processEndTag('option');
        }
        this.reconstructFormattingElements();
        this.insertElementFor(t);
        break;
      case 'optgroup':
        if (this.inScope('select')) {
          this.generateImpliedEndTags();
        } else if (this.currentElementIs('option')) {
          this.processEndTag('option');
        }
        this.reconstructFormattingElements();
        this.insertElementFor(t);
        break;
      case 'rb':
      case 'rtc':
        if (this.inScope('ruby')) {
          this.generateImpliedEndTags();
        }
        this.insertElementFor(t);
        break;
      case 'rp':
      case 'rt':
        if (this.inScope('ruby')) {
          this.generateImpliedEndTagsExcept('rtc');
        }
        this.insertElementFor(t);
        break;
      case 'area':
      case 'br':
      case 'embed':
      case 'img':
      case 'keygen':
      case 'wbr':
        this.reconstructFormattingElements();
        this.insertEmptyElementFor(t);
        this.framesetOk = false;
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
      case 'u': {
        this.reconstructFormattingElements();
        const el = this.insertElementFor(t);
        this.pushActiveFormattingElements(el);
        break;
      }
      default: {
        if (jpInBodyStartToHead.has(name)) {
          return this.processState(stInHead, t);
        }
        const st = jpTextState(name, jpNsHTML);
        if (st !== null) {
          this.handleTextState(t, st);
        } else if (jpInBodyStartPClosers.has(name)) {
          if (this.inButtonScope('p')) {
            this.processEndTag('p');
          }
          this.insertElementFor(t);
        } else if (jpApplets.has(name)) {
          this.reconstructFormattingElements();
          this.insertElementFor(t);
          this.insertMarkerToFormattingElements();
          this.framesetOk = false;
        } else if (jpMediaTags.has(name)) {
          this.insertEmptyElementFor(t);
        } else if (jpInBodyStartDrop.has(name)) {
          return false;
        } else {
          this.reconstructFormattingElements();
          this.insertElementFor(t);
        }
      }
    }
    return true;
  }

  inBodyEndTag(t: JpToken): boolean {
    const name = t.norm;
    switch (name) {
      case 'template':
        this.processState(stInHead, t);
        break;
      case 'sarcasm':
      case 'span':
        return this.anyOtherEndTag(t);
      case 'li':
        if (!this.inListItemScope(name)) {
          return false;
        }
        this.generateImpliedEndTagsExcept(name);
        this.popStackToClose(name);
        break;
      case 'body':
        if (!this.inScope('body')) {
          return false;
        }
        this.transition(stAfterBody);
        break;
      case 'html':
        if (!this.onStack('body')) {
          return false;
        }
        this.transition(stAfterBody);
        return this.process(t);
      case 'form':
        if (!this.isParsingTemplateContents()) {
          const currentForm = this.formEl;
          this.formEl = null;
          if (currentForm === null || !this.inScope(name)) {
            return false;
          }
          this.generateImpliedEndTags();
          this.removeFromStack(currentForm);
        } else {
          if (!this.inScope(name)) {
            return false;
          }
          this.generateImpliedEndTags();
          this.popStackToClose(name);
        }
        break;
      case 'p':
        if (!this.inButtonScope(name)) {
          this.processStartTag(name);
          return this.process(t);
        }
        this.generateImpliedEndTagsExcept(name);
        this.popStackToClose(name);
        break;
      case 'dd':
      case 'dt':
        if (!this.inScope(name)) {
          return false;
        }
        this.generateImpliedEndTagsExcept(name);
        this.popStackToClose(name);
        break;
      case 'h1':
      case 'h2':
      case 'h3':
      case 'h4':
      case 'h5':
      case 'h6':
        if (!this.hasHeadingInScope()) {
          return false;
        }
        this.generateImpliedEndTagsExcept(name);
        this.popStackToCloseSet(jpHeadings);
        break;
      case 'br':
        this.processStartTag('br');
        return false;
      default:
        if (jpAdoptionFormatters.has(name)) {
          return this.inBodyEndTagAdoption(t);
        } else if (jpInBodyEndClosers.has(name)) {
          if (!this.inScope(name)) {
            return false;
          }
          this.generateImpliedEndTags();
          this.popStackToClose(name);
        } else if (jpApplets.has(name)) {
          // Jsoup 这里写的是 inScope("name")（字面量），照搬
          if (!this.inScope('name')) {
            if (!this.inScope(name)) {
              return false;
            }
            this.generateImpliedEndTags();
            this.popStackToClose(name);
            this.clearFormattingElementsToLastMarker();
          }
        } else {
          return this.anyOtherEndTag(t);
        }
    }
    return true;
  }

  anyOtherEndTag(t: JpToken): boolean {
    const name = t.norm;
    if (this.getFromStack(name) === null) {
      return false;
    }
    for (let pos = this.stack.length - 1; pos >= 0; pos--) {
      const node = this.stack[pos];
      if (node.norm === name) {
        this.generateImpliedEndTagsExcept(name);
        this.popStackToClose(name);
        break;
      }
      if (this.isSpecial(node)) {
        return false;
      }
    }
    return true;
  }

  /** inBodyEndTagAdoption 对应 adoption agency 算法（Jsoup 的实现，外层最多 8 轮）。 */
  inBodyEndTagAdoption(t: JpToken): boolean {
    const subject = t.norm;
    if (this.currentElementIs(subject) && !this.isInActiveFormattingElements(this.currentElement())) {
      this.pop();
      return true;
    }
    for (let outer = 0; outer < 8; outer++) {
      const formatEl = this.getActiveFormattingElement(subject);
      if (formatEl === null) {
        return this.anyOtherEndTag(t);
      }
      let formatPos = -1;
      for (let i = this.stack.length - 1; i >= 0; i--) {
        if (this.stack[i] === formatEl) {
          formatPos = i;
          break;
        }
      }
      if (formatPos === -1) {
        this.removeFromActiveFormattingElements(formatEl);
        return true;
      }
      if (!this.inScopeEl(formatEl)) {
        return false;
      }
      let furthest: JpNode | null = null;
      let blockPos = formatPos + 1;
      for (; blockPos < this.stack.length; blockPos++) {
        const el = this.stack[blockPos];
        if (this.isSpecial(el)) {
          furthest = el;
          break;
        }
      }
      if (furthest === null) {
        while (this.currentElement() !== formatEl) {
          this.pop();
        }
        this.pop();
        this.removeFromActiveFormattingElements(formatEl);
        return true;
      }
      if (formatPos === 0) {
        return true;
      }
      const commonAncestor = this.stack[formatPos - 1];
      let bookmark = formatEl;
      let lastNode: JpNode = furthest;
      let inner = 0;
      for (let nodePos = blockPos - 1; ; nodePos--) {
        inner++;
        if (nodePos < 0 || nodePos >= this.stack.length) {
          return true;
        }
        let node = this.stack[nodePos];
        if (node === formatEl) {
          break;
        }
        if (inner > 3) {
          this.removeFromActiveFormattingElements(node);
        }
        if (!this.isInActiveFormattingElements(node)) {
          this.removeFromStack(node);
          continue;
        }
        const replacement = this.recreateElement(node);
        this.replaceActiveFormattingElement(node, replacement);
        this.stack[nodePos] = replacement;
        node = replacement;
        if (lastNode === furthest) {
          bookmark = node;
        }
        node.appendChild(lastNode);
        lastNode = node;
      }
      this.insertAdopted(lastNode, commonAncestor);
      const replacement = this.recreateElement(formatEl);
      replacement.appendChildren(furthest.children);
      furthest.appendChild(replacement);
      this.replaceFormattingElement(formatEl, replacement, bookmark);
      this.removeFromStack(formatEl);
      this.insertOnStackAfter(furthest, replacement);
    }
    return true;
  }

  sText(t: JpToken): boolean {
    if (t.isCharacter()) {
      this.insertCharacterNode(t);
    } else if (t.isEOF()) {
      this.pop();
      this.transition(this.origState);
      if (this.state === stText) {
        this.transition(stInBody);
      }
      return this.process(t);
    } else if (t.isEndTag()) {
      this.pop();
      this.transition(this.origState);
    }
    return true;
  }

  sInTable(t: JpToken): boolean {
    const anythingElse = (): boolean => {
      this.processWithFosterInserts(t);
      return true;
    };
    if (t.isCharacter() && this.hasCurrentElement() && jpTableFoster.has(this.currentElement().norm)) {
      this.pending = [];
      this.markInsertionMode();
      this.transition(stInTableText);
      return this.process(t);
    } else if (t.isComment()) {
      this.insertCommentNode(t);
      return true;
    } else if (t.isDoctype()) {
      return false;
    } else if (t.isStartTag()) {
      const name = t.norm;
      if (name === 'caption') {
        this.clearStackToTableContext();
        this.insertMarkerToFormattingElements();
        this.insertElementFor(t);
        this.transition(stInCaption);
      } else if (name === 'colgroup') {
        this.clearStackToTableContext();
        this.insertElementFor(t);
        this.transition(stInColumnGroup);
      } else if (name === 'col') {
        this.clearStackToTableContext();
        this.processStartTag('colgroup');
        return this.process(t);
      } else if (jpTableToBody.has(name)) {
        this.clearStackToTableContext();
        this.insertElementFor(t);
        this.transition(stInTableBody);
      } else if (jpTableAddBody.has(name)) {
        this.clearStackToTableContext();
        this.processStartTag('tbody');
        return this.process(t);
      } else if (name === 'table') {
        if (!this.inTableScope(name)) {
          return false;
        }
        this.popStackToClose(name);
        if (!this.resetInsertionMode()) {
          this.insertElementFor(t);
          return true;
        }
        return this.process(t);
      } else if (jpTableToHead.has(name)) {
        return this.processState(stInHead, t);
      } else if (name === 'noscript') {
        this.startNoscript(t);
      } else if (name === 'input') {
        if (!(t.hasAttributes() && jpEqualFold(t.attrGet('type'), 'hidden'))) {
          return anythingElse();
        }
        this.insertEmptyElementFor(t);
      } else if (name === 'form') {
        if (this.formEl !== null && !this.isParsingTemplateContents()) {
          return false;
        }
        this.insertFormElement(t, false);
      } else {
        return anythingElse();
      }
      return true;
    } else if (t.isEndTag()) {
      const name = t.norm;
      if (name === 'table') {
        if (!this.inTableScope(name)) {
          return false;
        }
        this.popStackToClose('table');
        this.resetInsertionMode();
      } else if (jpTableEndErr.has(name)) {
        return false;
      } else if (name === 'template') {
        this.processState(stInHead, t);
      } else {
        return anythingElse();
      }
      return true;
    } else if (t.isEOF()) {
      return this.processState(stInBody, t);
    }
    return anythingElse();
  }

  sInTableText(t: JpToken): boolean {
    if (t.isCharacter()) {
      t.normalizeNulls(false);
      if (t.data.val() !== '') {
        const cp = new JpToken(jtChar, { isCData: t.isCData });
        cp.hasNull = t.hasNull;
        cp.data.set(t.data.val());
        this.pending.push(cp);
      }
      return true;
    }
    if (this.pending.length > 0) {
      const list = this.pending;
      for (const c of list) {
        if (!jpIsWhitespaceToken(c)) {
          this.processWithFosterInserts(c);
        } else {
          this.insertCharacterNode(c);
        }
      }
      this.pending = [];
    }
    this.transition(this.origState);
    return this.process(t);
  }

  sInCaption(t: JpToken): boolean {
    if (t.isEndTag() && t.norm === 'caption') {
      if (!this.inTableScope('caption')) {
        return false;
      }
      this.generateImpliedEndTags();
      this.popStackToClose('caption');
      this.clearFormattingElementsToLastMarker();
      this.transition(stInTable);
    } else if ((t.isStartTag() && jpCellCol.has(t.norm)) || (t.isEndTag() && t.norm === 'table')) {
      if (!this.inTableScope('caption')) {
        return false;
      }
      this.generateImpliedEndTagsThorough(false);
      this.popStackToClose('caption');
      this.clearFormattingElementsToLastMarker();
      this.transition(stInTable);
      this.sInTable(t);
    } else if (t.isEndTag() && jpCaptionIgnore.has(t.norm)) {
      return false;
    } else {
      return this.processState(stInBody, t);
    }
    return true;
  }

  sInColumnGroup(t: JpToken): boolean {
    const anythingElse = (): boolean => {
      if (!this.currentElementIs('colgroup')) {
        return false;
      }
      this.pop();
      this.transition(stInTable);
      this.process(t);
      return true;
    };
    if (jpIsWhitespaceToken(t)) {
      this.insertCharacterNode(t);
      return true;
    }
    switch (t.typ) {
      case jtComment:
        this.insertCommentNode(t);
        break;
      case jtDoctype:
        break;
      case jtStart:
        switch (t.norm) {
          case 'html':
            return this.processState(stInBody, t);
          case 'col':
            this.insertEmptyElementFor(t);
            break;
          case 'template':
            this.processState(stInHead, t);
            break;
          default:
            return anythingElse();
        }
        break;
      case jtEnd:
        switch (t.norm) {
          case 'colgroup':
            if (!this.currentElementIs('colgroup')) {
              return false;
            }
            this.pop();
            this.transition(stInTable);
            break;
          case 'col':
            return false;
          case 'template':
            this.processState(stInHead, t);
            break;
          default:
            return anythingElse();
        }
        break;
      case jtEOF:
        return this.processState(stInBody, t);
      default:
        return anythingElse();
    }
    return true;
  }

  sInTableBody(t: JpToken): boolean {
    const anythingElse = (): boolean => this.processState(stInTable, t);
    const exitTableBody = (): boolean => {
      if (!(this.inTableScope('tbody') || this.inTableScope('thead') || this.inTableScope('tfoot'))) {
        return false;
      }
      this.clearStackToTableBodyContext();
      this.processEndTag(this.currentElement().norm);
      return this.process(t);
    };
    switch (t.typ) {
      case jtStart: {
        const name = t.norm;
        if (name === 'tr') {
          this.clearStackToTableBodyContext();
          this.insertElementFor(t);
          this.transition(stInRow);
        } else if (jpCellNames.has(name)) {
          this.processStartTag('tr');
          return this.process(t);
        } else if (jpTableBodyExit.has(name)) {
          return exitTableBody();
        } else {
          return anythingElse();
        }
        break;
      }
      case jtEnd: {
        const name = t.norm;
        if (jpTableEndIgnore.has(name)) {
          if (!this.inTableScope(name)) {
            return false;
          }
          this.clearStackToTableBodyContext();
          this.pop();
          this.transition(stInTable);
        } else if (name === 'table') {
          return exitTableBody();
        } else if (jpTableBodyEndIgnore.has(name)) {
          return false;
        } else {
          return anythingElse();
        }
        break;
      }
      default:
        return anythingElse();
    }
    return true;
  }

  sInRow(t: JpToken): boolean {
    const anythingElse = (): boolean => this.processState(stInTable, t);
    if (t.isStartTag()) {
      const name = t.norm;
      if (jpCellNames.has(name)) {
        this.clearStackToTableRowContext();
        this.insertElementFor(t);
        this.transition(stInCell);
        this.insertMarkerToFormattingElements();
      } else if (jpRowMissing.has(name)) {
        if (!this.inTableScope('tr')) {
          return false;
        }
        this.clearStackToTableRowContext();
        this.pop();
        this.transition(stInTableBody);
        return this.process(t);
      } else {
        return anythingElse();
      }
    } else if (t.isEndTag()) {
      const name = t.norm;
      if (name === 'tr') {
        if (!this.inTableScope(name)) {
          return false;
        }
        this.clearStackToTableRowContext();
        this.pop();
        this.transition(stInTableBody);
      } else if (name === 'table') {
        if (!this.inTableScope('tr')) {
          return false;
        }
        this.clearStackToTableRowContext();
        this.pop();
        this.transition(stInTableBody);
        return this.process(t);
      } else if (jpTableToBody.has(name)) {
        if (!this.inTableScope(name)) {
          return false;
        }
        if (!this.inTableScope('tr')) {
          return false;
        }
        this.clearStackToTableRowContext();
        this.pop();
        this.transition(stInTableBody);
        return this.process(t);
      } else if (jpRowIgnore.has(name)) {
        return false;
      } else {
        return anythingElse();
      }
    } else {
      return anythingElse();
    }
    return true;
  }

  sInCell(t: JpToken): boolean {
    const anythingElse = (): boolean => this.processState(stInBody, t);
    const closeCell = (): void => {
      if (this.inTableScope('td')) {
        this.processEndTag('td');
      } else {
        this.processEndTag('th');
      }
    };
    if (t.isEndTag()) {
      const name = t.norm;
      if (jpCellNames.has(name)) {
        if (!this.inTableScope(name)) {
          this.transition(stInRow);
          return false;
        }
        this.generateImpliedEndTags();
        this.popStackToClose(name);
        this.clearFormattingElementsToLastMarker();
        this.transition(stInRow);
      } else if (jpCellBody.has(name)) {
        return false;
      } else if (jpCellTable.has(name)) {
        if (!this.inTableScope(name)) {
          return false;
        }
        closeCell();
        return this.process(t);
      } else {
        return anythingElse();
      }
    } else if (t.isStartTag() && jpCellCol.has(t.norm)) {
      if (!(this.inTableScope('td') || this.inTableScope('th'))) {
        return false;
      }
      closeCell();
      return this.process(t);
    } else {
      return anythingElse();
    }
    return true;
  }

  sInTemplate(t: JpToken): boolean {
    switch (t.typ) {
      case jtChar:
      case jtComment:
      case jtDoctype:
        this.processState(stInBody, t);
        break;
      case jtStart: {
        const name = t.norm;
        if (jpTemplateToHead.has(name)) {
          this.processState(stInHead, t);
        } else if (jpTemplateToTable.has(name)) {
          this.popTemplateMode();
          this.pushTemplateMode(stInTable);
          this.transition(stInTable);
          return this.process(t);
        } else if (name === 'col') {
          this.popTemplateMode();
          this.pushTemplateMode(stInColumnGroup);
          this.transition(stInColumnGroup);
          return this.process(t);
        } else if (name === 'tr') {
          this.popTemplateMode();
          this.pushTemplateMode(stInTableBody);
          this.transition(stInTableBody);
          return this.process(t);
        } else if (name === 'td' || name === 'th') {
          this.popTemplateMode();
          this.pushTemplateMode(stInRow);
          this.transition(stInRow);
          return this.process(t);
        } else {
          this.popTemplateMode();
          this.pushTemplateMode(stInBody);
          this.transition(stInBody);
          return this.process(t);
        }
        break;
      }
      case jtEnd:
        if (t.norm !== 'template') {
          return false;
        }
        this.processState(stInHead, t);
        break;
      case jtEOF:
        if (!this.onStack('template')) {
          return true;
        }
        while (this.onStack('template')) {
          this.popStackToClose('template');
          this.clearFormattingElementsToLastMarker();
          this.popTemplateMode();
          this.resetInsertionMode();
        }
        return this.process(t);
    }
    return true;
  }

  sAfterBody(t: JpToken): boolean {
    const html = this.getFromStack('html');
    if (jpIsWhitespaceToken(t)) {
      // 超出规范：body 还在栈上，但空白要放到 html 节点里（即 </body> 之后）
      if (html !== null) {
        this.insertCharacterToElement(t, html);
      } else {
        this.processState(stInBody, t);
      }
    } else if (t.isComment()) {
      if (html !== null) {
        this.insertCommentNodeTo(t, html);
      } else {
        this.insertCommentNode(t);
      }
    } else if (t.isDoctype()) {
      return false;
    } else if (t.isStartTag() && t.norm === 'html') {
      return this.processState(stInBody, t);
    } else if (t.isEndTag() && t.norm === 'html') {
      if (this.isFragmentParsing()) {
        return false;
      }
      this.transition(stAfterAfterBody);
    } else if (t.isEOF()) {
      // 忽略
    } else {
      this.resetBody();
      return this.process(t);
    }
    return true;
  }

  processFramesetCharacters(t: JpToken): void {
    const data = t.charData();
    if (jpIsBlank(data)) {
      this.insertCharacterNode(t);
      return;
    }
    let ws = '';
    for (let i = 0; i < data.length; i++) {
      const c = data.charAt(i);
      if (jpIsWS(c)) {
        ws += c;
      }
    }
    if (ws.length > 0) {
      t.data.set(ws);
      t.hasNull = false;
      this.insertCharacterNode(t);
    }
  }

  sInFrameset(t: JpToken): boolean {
    if (t.isCharacter()) {
      this.processFramesetCharacters(t);
    } else if (t.isComment()) {
      this.insertCommentNode(t);
    } else if (t.isDoctype()) {
      return false;
    } else if (t.isStartTag()) {
      switch (t.norm) {
        case 'html':
          return this.processState(stInBody, t);
        case 'frameset':
          this.insertElementFor(t);
          break;
        case 'frame':
          this.insertEmptyElementFor(t);
          break;
        case 'noframes':
          return this.processState(stInHead, t);
        default:
          return false;
      }
    } else if (t.isEndTag() && t.norm === 'frameset') {
      if (!this.currentElementIs('frameset')) {
        return false;
      }
      this.pop();
      if (!this.isFragmentParsing() && !this.currentElementIs('frameset')) {
        this.transition(stAfterFrameset);
      }
    } else if (t.isEOF()) {
      if (!this.currentElementIs('html')) {
        return true;
      }
    } else {
      return false;
    }
    return true;
  }

  sAfterFrameset(t: JpToken): boolean {
    if (t.isCharacter()) {
      this.processFramesetCharacters(t);
    } else if (t.isComment()) {
      this.insertCommentNode(t);
    } else if (t.isDoctype()) {
      return false;
    } else if (t.isStartTag() && t.norm === 'html') {
      return this.processState(stInBody, t);
    } else if (t.isEndTag() && t.norm === 'html') {
      this.transition(stAfterAfterFrameset);
    } else if (t.isStartTag() && t.norm === 'noframes') {
      return this.processState(stInHead, t);
    } else if (t.isEOF()) {
      // 忽略
    } else {
      return false;
    }
    return true;
  }

  sAfterAfterBody(t: JpToken): boolean {
    if (t.isComment()) {
      this.insertCommentNodeTo(t, this.doc);
    } else if (t.isDoctype() || (t.isStartTag() && t.norm === 'html')) {
      return this.processState(stInBody, t);
    } else if (jpIsWhitespaceToken(t)) {
      // 超出规范：body 和 html 还在栈上，但空白放到 </html> 之后（文档层）
      this.insertCharacterToElement(t, this.doc);
    } else if (t.isEOF()) {
      // 忽略
    } else {
      this.resetBody();
      return this.process(t);
    }
    return true;
  }

  sAfterAfterFrameset(t: JpToken): boolean {
    if (t.isComment()) {
      this.insertCommentNodeTo(t, this.doc);
    } else if (t.isDoctype() || jpIsWhitespaceToken(t) || (t.isStartTag() && t.norm === 'html')) {
      return this.processState(stInBody, t);
    } else if (t.isEOF()) {
      // 忽略
    } else if (t.isStartTag() && t.norm === 'noframes') {
      return this.processState(stInHead, t);
    } else {
      return false;
    }
    return true;
  }

  sForeign(t: JpToken): boolean {
    switch (t.typ) {
      case jtChar: {
        const disable = this.framesetOk && !jpIsBlank(t.charData().replaceAll('\0', ''));
        this.insertCharacterNodeR(t, true);
        if (disable) {
          this.framesetOk = false;
        }
        break;
      }
      case jtComment:
        this.insertCommentNode(t);
        break;
      case jtDoctype:
        break;
      case jtStart: {
        if (jpForeignToHTML.has(t.norm)) {
          return this.breakoutToHTML(t);
        }
        if (t.norm === 'font' && (t.hasAttrIgnoreCase('color') || t.hasAttrIgnoreCase('face') || t.hasAttrIgnoreCase('size'))) {
          return this.breakoutToHTML(t);
        }
        const ns = this.currentElNs();
        this.insertForeignElementFor(t, ns);
        if (ns === jpNsSVG && t.norm === 'script') {
          this.tk.transition(tsScriptData);
        }
        break;
      }
      case jtEnd: {
        if (t.norm === 'br' || t.norm === 'p') {
          return this.breakoutToHTML(t);
        }
        if (t.norm === 'script' && this.currentElementIsNS('script', jpNsSVG)) {
          this.pop();
          return true;
        }
        let i = this.stack.length - 1;
        let el = this.stack[i];
        while (i !== 0) {
          if (el.norm === t.norm) {
            this.popStackToCloseAnyNamespace(el.norm);
            return true;
          }
          i--;
          el = this.stack[i];
          if (el.isHTML()) {
            return this.processState(this.state, t);
          }
        }
        break;
      }
    }
    return true;
  }

  breakoutToHTML(t: JpToken): boolean {
    while (this.stack.length > 0) {
      const cur = this.currentElement();
      if (cur.isHTML() || jpIsMathmlTextIntegration(cur) || jpIsHTMLIntegration(cur)) {
        break;
      }
      this.pop();
    }
    return this.processState(this.state, t);
  }
}

/** jpParseDocument 对应 Jsoup.parse(html)：返回 Document 与「见过自闭合」的外来标签集合。 */
function jpParseDocument(input: string): [JpNode, Set<string>] {
  const tb = new JpBuilder(input);
  tb.run();
  return [tb.doc, tb.seen];
}

/** jpParseBodyFragment 对应 Jsoup.parseBodyFragment(html)：以 body 为上下文解析，返回装着结果的 body 副本。 */
function jpParseBodyFragment(input: string): [JpNode, Set<string>] {
  const tb = new JpBuilder(input);
  tb.fragmentParsing = true;
  const contextEl = jpMakeNode(jpElement, { name: 'body', norm: 'body', ns: jpNsHTML });
  const fragRoot = jpMakeNode(jpElement, { name: 'html', norm: 'html', ns: jpNsHTML });
  tb.contextEl = contextEl;
  tb.fragRoot = fragRoot;
  tb.doc.appendChild(contextEl);
  tb.push(fragRoot);
  tb.resetInsertionMode();
  tb.run();
  return [contextEl, tb.seen];
}
