package mail

// 对应 MailTemplateServiceImpl#formatMailTemplateContent 在参数替换之后的 Jsoup 处理：
// 整篇文档按 Jsoup.parse、片段按 Jsoup.parseBodyFragment 解析，prettyPrint(false) 输出，<pre> 改写为 <div>。
//
// golang.org/x/net/html 的树构建与 Jsoup 1.24.1 有大量差异（Jsoup 保留 <html>/<head> 之间的空白、保留 CR、
// <?...?> 解析成处理指令、无参数属性与 attr="" 输出不同、</body> 之后的空白放到 </html> 之后、noscript 当作普通标记解析、
// SVG 自闭合记忆等），因此这里逐段移植 Jsoup 的 Tokeniser、HtmlTreeBuilder、HtmlTreeBuilderState 与 Printer，
// 不依赖任何 HTML 解析库。唯一借用的标准库解析能力是标准库 html.UnescapeString 内置的 HTML5 命名实体表
// （jpEntityCodepoints；与 Jsoup 的 2125 个带分号实体名一一对应，仅缺 nGt、nLt 两个双码点实体，已手工补上，
// 全部实体名的有分号/无分号写法都在差分语料中），其余只用 regexp、strings、unicode/utf8。
// 期望值来自 Jsoup 1.24.1 的实测输出（output/go/mail-probe/Probe.java），差分测试见 jsoup_test.go。
//
// 移植自 Jsoup 1.24.1：Copyright (c) 2009-2026 Jonathan Hedley <https://jsoup.org/>，MIT 许可，全文见同目录 NOTICE。
//
// 已知差异：
//   - 输入需为合法 UTF-8（Java 侧字符串来自 JSON 解码，不会有非法字节；Go 里的非法字节会原样透传，不做 U+FFFD 替换）；
//   - 除此之外，差分语料（手选、随机、变异共 8743 个用例，含 U+FFFF、NUL、CR、孤立代理项、超深嵌套、超多属性）全部逐字节一致。

import (
	"html"
	"regexp"
	"strings"
	"unicode/utf8"
)

// jpDocumentPattern 对应 Java PATTERN_HTML_DOCUMENT：CASE_INSENSITIVE 只折叠 ASCII，\s 为 [ \t\n\x0B\f\r]。
var jpDocumentPattern = regexp.MustCompile(`(?i)<(?:!doctype|html|head|body)[ \t\n\x0B\f\r/>]`)

// FormatHTML 对应 formatMailTemplateContent 中参数替换之后的步骤：空串原样返回；
// 命中 PATTERN_HTML_DOCUMENT 时整篇解析并输出整篇，否则按 body 片段解析并只输出 body 的内部 HTML。
// 所有 <pre> 改为不带属性的 <div>，<pre> 内恰好只有一个 <code> 子元素时同时清除 <code> 的属性。
func FormatHTML(content string) string {
	if content == "" {
		return content
	}
	full := jpDocumentPattern.MatchString(content)
	var root *jpNode
	var seen map[string]bool
	if full {
		root, seen = jpParseDocument(content)
	} else {
		root, seen = jpParseBodyFragment(content)
	}
	jpRewritePre(root)
	var sb strings.Builder
	p := &jpPrinter{sb: &sb, seen: seen}
	for _, c := range root.children {
		p.node(c)
	}
	return sb.String()
}

// jpRewritePre 按文档顺序处理 document.select("pre")：先收集再改写，与 Jsoup 的 Elements 快照一致。
func jpRewritePre(root *jpNode) {
	var pres []*jpNode
	var walk func(n *jpNode)
	walk = func(n *jpNode) {
		for _, c := range n.children {
			if c.kind == jpElement {
				if c.norm == "pre" {
					pres = append(pres, c)
				}
				walk(c)
			}
		}
	}
	walk(root)
	for _, pre := range pres {
		if len(pre.children) == 1 && pre.children[0].kind == jpElement && pre.children[0].norm == "code" {
			pre.children[0].attrs = nil
		}
		pre.name, pre.norm, pre.attrs = "div", "div", nil
	}
}

// ========== DOM ==========

type jpKind uint8

const (
	jpDocument jpKind = iota
	jpElement
	jpText
	jpData  // script、style 等的原始文本，输出不转义
	jpCData // <![CDATA[...]]>（仅外来内容里出现）
	jpComment
	jpPI // 处理指令 <?target data?>
	jpDoctype
)

const (
	jpNsHTML = "html"
	jpNsSVG  = "svg"
	jpNsMath = "math"
)

// jpAttr 的 hasVal 为 false 对应 Jsoup 的 null 值（`<p foo>` 的 foo），输出时折叠成不带等号的形式。
type jpAttr struct {
	key    string
	val    string
	hasVal bool
}

type jpNode struct {
	kind     jpKind
	parent   *jpNode
	children []*jpNode

	// 元素：name 为输出的标签名，norm 为小写名，ns 为命名空间
	name, norm, ns string
	attrs          []jpAttr

	// 文本、注释、数据、处理指令的内容；处理指令的 target
	data, target string

	// doctype：pubSys 为 "PUBLIC"/"SYSTEM"（未出现时为空）
	dtName, pubSys, publicID, systemID string

	quirks bool // 仅 Document：怪异模式
}

func (n *jpNode) indexOf(c *jpNode) int {
	for i := len(n.children) - 1; i >= 0; i-- {
		if n.children[i] == c {
			return i
		}
	}
	return -1
}

// detach 对应 Node.remove()。
func (n *jpNode) detach() {
	if n.parent == nil {
		return
	}
	p := n.parent
	if i := p.indexOf(n); i >= 0 {
		p.children = append(p.children[:i], p.children[i+1:]...)
	}
	n.parent = nil
}

// appendChild 对应 Element.appendChild：先从原父节点摘下。
func (n *jpNode) appendChild(c *jpNode) {
	c.detach()
	c.parent = n
	n.children = append(n.children, c)
}

// appendChildren 对应 Element.appendChildren(list)：先复制列表，再逐个移动。
func (n *jpNode) appendChildren(list []*jpNode) {
	cp := append([]*jpNode(nil), list...)
	for _, c := range cp {
		n.appendChild(c)
	}
}

// before 对应 Node.before(node)：node 插到 n 之前（node 已先摘下）。
func (n *jpNode) before(c *jpNode) {
	p := n.parent
	c.detach()
	i := p.indexOf(n)
	c.parent = p
	p.children = append(p.children, nil)
	copy(p.children[i+1:], p.children[i:])
	p.children[i] = c
}

func (n *jpNode) hasAttr(key string) bool {
	for _, a := range n.attrs {
		if a.key == key {
			return true
		}
	}
	return false
}

// attrOf 对应 Element.attr(key)：按 ASCII 忽略大小写取值，缺失或 null 时为空串。
func (n *jpNode) attrOf(key string) string {
	for _, a := range n.attrs {
		if jpEqualFold(a.key, key) {
			return a.val
		}
	}
	return ""
}

func jpEqualFold(a, b string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := 0; i < len(a); i++ {
		x, y := a[i], b[i]
		if x >= 'A' && x <= 'Z' {
			x += 'a' - 'A'
		}
		if y >= 'A' && y <= 'Z' {
			y += 'a' - 'A'
		}
		if x != y {
			return false
		}
	}
	return true
}

// jpLower 对应 Normalizer.asciiLowerCase。
func jpLower(s string) string {
	for i := 0; i < len(s); i++ {
		if s[i] >= 'A' && s[i] <= 'Z' {
			b := []byte(s)
			for j := i; j < len(b); j++ {
				if b[j] >= 'A' && b[j] <= 'Z' {
					b[j] += 'a' - 'A'
				}
			}
			return string(b)
		}
	}
	return s
}

func jpIsWS(c rune) bool {
	return c == ' ' || c == '\t' || c == '\n' || c == '\f' || c == '\r'
}

// jpIsBlank 对应 StringUtil.isBlank：空串或只含 HTML 空白。
func jpIsBlank(s string) bool {
	for _, c := range s {
		if !jpIsWS(c) {
			return false
		}
	}
	return true
}

// ========== 标签表 ==========

func jpSet(names ...string) map[string]bool {
	m := make(map[string]bool, len(names))
	for _, n := range names {
		m[n] = true
	}
	return m
}

var (
	jpVoidTags = jpSet("meta", "link", "base", "frame", "img", "br", "wbr", "embed", "hr", "input", "keygen", "col",
		"area", "basefont", "bgsound", "param", "source", "track")
	jpDataTags    = jpSet("iframe", "noembed", "noframes", "script", "style", "xmp")
	jpRcdataTags  = jpSet("title", "textarea")
	jpScopeTags   = jpSet("applet", "caption", "html", "marquee", "object", "select", "table", "td", "template", "th")
	jpMathScope   = jpSet("annotation-xml", "mi", "mn", "mo", "ms", "mtext")
	jpSvgScope    = jpSet("desc", "foreignobject", "title")
	jpListScope   = jpSet("ol", "ul")
	jpButtonScope = jpSet("button")
	jpTableScope  = jpSet("html", "table", "template")
	jpImpliedEnd  = jpSet("dd", "dt", "li", "optgroup", "option", "p", "rb", "rp", "rt", "rtc")
	jpThorough    = jpSet("caption", "colgroup", "dd", "dt", "li", "optgroup", "option", "p", "rb", "rp", "rt", "rtc",
		"tbody", "td", "tfoot", "th", "thead", "tr")
	jpSpecialTags = jpSet("address", "applet", "area", "article", "aside", "base", "basefont", "bgsound", "blockquote",
		"body", "br", "button", "caption", "center", "col", "colgroup", "dd", "details", "dir", "div", "dl", "dt", "embed",
		"fieldset", "figcaption", "figure", "footer", "form", "frame", "frameset", "h1", "h2", "h3", "h4", "h5", "h6",
		"head", "header", "hgroup", "hr", "html", "iframe", "img", "input", "keygen", "li", "link", "listing", "main",
		"marquee", "menu", "meta", "nav", "noembed", "noframes", "noscript", "object", "ol", "p", "param", "plaintext",
		"pre", "script", "search", "section", "select", "source", "style", "summary", "table", "tbody", "td", "template",
		"textarea", "tfoot", "th", "thead", "title", "tr", "track", "ul", "wbr", "xmp")
)

// 对应 HtmlTagOptions 的位
const (
	jpOptScope = 1 << iota
	jpOptListScope
	jpOptButtonScope
	jpOptTableScope
	jpOptImpliedEnd
	jpOptThorough
	jpOptSpecial
)

func jpOptions(norm, ns string) int {
	opts := 0
	switch ns {
	case jpNsHTML:
		if jpImpliedEnd[norm] {
			opts |= jpOptImpliedEnd
		}
		if jpThorough[norm] {
			opts |= jpOptThorough
		}
		if jpScopeTags[norm] {
			opts |= jpOptScope
		}
		if jpListScope[norm] {
			opts |= jpOptListScope
		}
		if jpButtonScope[norm] {
			opts |= jpOptButtonScope
		}
		if jpTableScope[norm] {
			opts |= jpOptTableScope
		}
		if jpSpecialTags[norm] {
			opts |= jpOptSpecial
		}
	case jpNsMath:
		if jpMathScope[norm] {
			opts |= jpOptScope | jpOptSpecial
		}
	case jpNsSVG:
		if jpSvgScope[norm] {
			opts |= jpOptScope | jpOptSpecial
		}
	}
	return opts
}

func (n *jpNode) opts() int { return jpOptions(n.norm, n.ns) }

func (n *jpNode) isHTML() bool { return n.ns == jpNsHTML }

func (n *jpNode) isHTMLNamed(name string) bool { return n.ns == jpNsHTML && n.norm == name }

// isDataTag 对应 tag.is(Tag.Data)：HTML 的 iframe、noembed、noframes、script、style、xmp 与 SVG 的 script。
func (n *jpNode) isDataTag() bool {
	switch n.ns {
	case jpNsHTML:
		return jpDataTags[n.norm]
	case jpNsSVG:
		return n.norm == "script"
	}
	return false
}

// ========== 输出（Printer，prettyPrint=false，HTML 语法，base 转义，UTF-8） ==========

type jpPrinter struct {
	sb   *strings.Builder
	seen map[string]bool // 解析中见过自闭合写法的外来标签（Jsoup 的 Tag 在一次解析内共享）
}

func (p *jpPrinter) node(n *jpNode) {
	sb := p.sb
	switch n.kind {
	case jpText:
		jpEscape(sb, n.data, false)
	case jpData:
		sb.WriteString(n.data)
	case jpCData:
		sb.WriteString("<![CDATA[")
		sb.WriteString(n.data)
		sb.WriteString("]]>")
	case jpComment:
		sb.WriteString("<!--")
		sb.WriteString(n.data)
		sb.WriteString("-->")
	case jpPI:
		sb.WriteString("<?")
		sb.WriteString(n.target)
		sb.WriteByte(' ')
		sb.WriteString(n.data)
		sb.WriteString("?>")
	case jpDoctype:
		p.doctype(n)
	case jpElement:
		p.element(n)
	}
}

// doctype 对应 DocumentType#outerHtmlHead：没有 PUBLIC/SYSTEM 标识时写小写 <!doctype。
func (p *jpPrinter) doctype(n *jpNode) {
	sb := p.sb
	if jpIsBlank(n.publicID) && jpIsBlank(n.systemID) {
		sb.WriteString("<!doctype")
	} else {
		sb.WriteString("<!DOCTYPE")
	}
	if !jpIsBlank(n.dtName) {
		sb.WriteByte(' ')
		sb.WriteString(n.dtName)
	}
	if !jpIsBlank(n.pubSys) {
		sb.WriteByte(' ')
		sb.WriteString(n.pubSys)
	}
	if !jpIsBlank(n.publicID) {
		sb.WriteString(` "`)
		sb.WriteString(n.publicID)
		sb.WriteByte('"')
	}
	if !jpIsBlank(n.systemID) {
		q := byte('"')
		if strings.IndexByte(n.systemID, '"') >= 0 {
			q = '\''
		}
		sb.WriteByte(' ')
		sb.WriteByte(q)
		sb.WriteString(n.systemID)
		sb.WriteByte(q)
	}
	sb.WriteByte('>')
}

func (p *jpPrinter) element(n *jpNode) {
	sb := p.sb
	sb.WriteByte('<')
	sb.WriteString(n.name)
	p.attributes(n.attrs)
	void := n.ns == jpNsHTML && jpVoidTags[n.norm]
	if len(n.children) == 0 || void {
		switch {
		case n.ns != jpNsHTML && p.seen[n.ns+":"+n.name]:
			sb.WriteString(" />")
		case void:
			sb.WriteByte('>')
		default:
			sb.WriteString("></")
			sb.WriteString(n.name)
			sb.WriteByte('>')
		}
		return
	}
	sb.WriteByte('>')
	// pre、listing、textarea 的首个换行会被解析器吞掉，保留下来的开头换行补一个
	if n.ns == jpNsHTML && (n.norm == "pre" || n.norm == "listing" || n.norm == "textarea") {
		if f := n.children[0]; f.kind == jpText || f.kind == jpCData {
			if strings.HasPrefix(f.data, "\n") || strings.HasPrefix(f.data, "\r") {
				sb.WriteByte('\n')
			}
		}
	}
	for _, c := range n.children {
		p.node(c)
	}
	sb.WriteString("</")
	sb.WriteString(n.name)
	sb.WriteByte('>')
}

// jpBooleanAttrs 对应 Attribute.booleanAttributes。
var jpBooleanAttrs = jpSet("allowfullscreen", "async", "autofocus", "checked", "compact", "declare", "default", "defer",
	"disabled", "formnovalidate", "hidden", "inert", "ismap", "itemscope", "multiple", "muted", "nohref", "noresize",
	"noshade", "novalidate", "nowrap", "open", "readonly", "required", "reversed", "seamless", "selected", "sortable",
	"truespeed", "typemustmatch")

// attributes 对应 Attributes#html：非法属性名按 [\x00-\x1f\x7f-\x9f "'/=]+ 替换成 _，
// 替换后与已有名字（忽略大小写）重名时前面再补 _。
func (p *jpPrinter) attributes(attrs []jpAttr) {
	if len(attrs) == 0 {
		return
	}
	var used map[string]bool
	for _, a := range attrs {
		key := a.key
		valid := jpValidKey(key)
		if valid != key {
			if used == nil {
				used = make(map[string]bool, len(attrs))
				for _, b := range attrs {
					used[jpLower(b.key)] = true
				}
			}
			for used[jpLower(valid)] {
				valid = "_" + valid
			}
			used[jpLower(valid)] = true
		}
		p.sb.WriteByte(' ')
		p.sb.WriteString(valid)
		collapse := !a.hasVal || ((a.val == "" || jpEqualFold(a.val, valid)) && jpBooleanAttrs[jpLower(valid)])
		if !collapse {
			p.sb.WriteString(`="`)
			jpEscape(p.sb, a.val, true)
			p.sb.WriteByte('"')
		}
	}
}

func jpBadKeyChar(c rune) bool {
	return c <= 0x1f || (c >= 0x7f && c <= 0x9f) || c == ' ' || c == '"' || c == '\'' || c == '/' || c == '='
}

// jpValidKey 对应 Attribute.getValidKey(key, html)。
func jpValidKey(key string) string {
	if key == "" {
		return "_"
	}
	bad := false
	for _, c := range key {
		if jpBadKeyChar(c) {
			bad = true
			break
		}
	}
	if !bad {
		return key
	}
	var sb strings.Builder
	inRun := false
	for _, c := range key {
		if jpBadKeyChar(c) {
			if !inRun {
				sb.WriteByte('_')
				inRun = true
			}
			continue
		}
		inRun = false
		sb.WriteRune(c)
	}
	return sb.String()
}

// jpEscape 对应 Entities.escape（base 模式、UTF-8）：& < > 与 U+00A0 转义；属性里还转义 "；
// 小于 0x20（制表、换行、回车除外）与孤立代理项写成 &#x..;。
func jpEscape(sb *strings.Builder, s string, inAttr bool) {
	for i := 0; i < len(s); {
		c := s[i]
		if c < utf8.RuneSelf {
			i++
			switch c {
			case '&':
				sb.WriteString("&amp;")
			case '<':
				sb.WriteString("&lt;")
			case '>':
				sb.WriteString("&gt;")
			case '"':
				if inAttr {
					sb.WriteString("&quot;")
				} else {
					sb.WriteByte(c)
				}
			case '\t', '\n', '\r':
				sb.WriteByte(c)
			default:
				if c < 0x20 {
					sb.WriteString("&#x")
					sb.WriteString(jpHex(int(c)))
					sb.WriteByte(';')
				} else {
					sb.WriteByte(c)
				}
			}
			continue
		}
		r, size := utf8.DecodeRuneInString(s[i:])
		if r == utf8.RuneError && size == 1 {
			if cp, n := jpDecodeSurrogate(s[i:]); n > 0 {
				i += n
				// 高代理项后紧跟低代理项：Java 里是一个合法的补充字符
				if cp < 0xDC00 {
					if lo, m := jpDecodeSurrogate(s[i:]); m > 0 && lo >= 0xDC00 {
						i += m
						sb.WriteRune(rune(0x10000 + (cp-0xD800)<<10 + (lo - 0xDC00)))
						continue
					}
				}
				sb.WriteString("&#x")
				sb.WriteString(jpHex(cp))
				sb.WriteByte(';')
				continue
			}
		}
		i += size
		if r == 0xA0 {
			sb.WriteString("&nbsp;")
		} else {
			sb.WriteString(s[i-size : i])
		}
	}
}

func jpHex(v int) string {
	const digits = "0123456789abcdef"
	if v == 0 {
		return "0"
	}
	var b [8]byte
	i := len(b)
	for v > 0 {
		i--
		b[i] = digits[v&15]
		v >>= 4
	}
	return string(b[i:])
}

// jpDecodeSurrogate 读出 WTF-8 编码的孤立代理项（ED A0..BF 80..BF），返回码点和字节数；不是则返回 0。
func jpDecodeSurrogate(s string) (int, int) {
	if len(s) >= 3 && s[0] == 0xED && s[1] >= 0xA0 && s[1] <= 0xBF && s[2] >= 0x80 && s[2] <= 0xBF {
		return 0xD000 + int(s[1]&0x3F)<<6 + int(s[2]&0x3F), 3
	}
	return 0, 0
}

// jpCodePointString 把码点转成字符串；代理项码点按 WTF-8 保存，输出时再还原成 &#x..;。
func jpCodePointString(cp int) string {
	if cp >= 0xD800 && cp <= 0xDFFF {
		return string([]byte{0xED, byte(0x80 | (cp>>6)&0x3F), byte(0x80 | cp&0x3F)})
	}
	return string(rune(cp))
}

// jpEntityCodepoints 对应 Entities.codepointsForName：用标准库 html 包的 HTML5 实体表（与 Jsoup 的 2125 个名字一致，
// 仅缺 nGt、nLt 两个双码点实体，这里补上）。
func jpEntityCodepoints(name string) (string, bool) {
	switch name {
	case "nGt":
		return "≫⃒", true
	case "nLt":
		return "≪⃒", true
	}
	full := "&" + name + ";"
	got := html.UnescapeString(full)
	// 真实实体展开后最多 2 个字符；未知名字要么原样返回，要么只展开其中的传统前缀（至少 3 个字符）
	if got == full || utf8.RuneCountInString(got) > 2 {
		return "", false
	}
	return got, true
}

// jpBaseEntities 对应 Jsoup 的 base 转义集（也是不带分号也能识别的 106 个传统实体）。
var jpBaseEntities = jpSet("AElig", "AMP", "Aacute", "Acirc", "Agrave", "Aring", "Atilde", "Auml", "COPY", "Ccedil",
	"ETH", "Eacute", "Ecirc", "Egrave", "Euml", "GT", "Iacute", "Icirc", "Igrave", "Iuml", "LT", "Ntilde", "Oacute",
	"Ocirc", "Ograve", "Oslash", "Otilde", "Ouml", "QUOT", "REG", "THORN", "Uacute", "Ucirc", "Ugrave", "Uuml", "Yacute",
	"aacute", "acirc", "acute", "aelig", "agrave", "amp", "aring", "atilde", "auml", "brvbar", "ccedil", "cedil", "cent",
	"copy", "curren", "deg", "divide", "eacute", "ecirc", "egrave", "eth", "euml", "frac12", "frac14", "frac34", "gt",
	"iacute", "icirc", "iexcl", "igrave", "iquest", "iuml", "laquo", "lt", "macr", "micro", "middot", "nbsp", "not",
	"ntilde", "oacute", "ocirc", "ograve", "ordf", "ordm", "oslash", "otilde", "ouml", "para", "plusmn", "pound", "quot",
	"raquo", "reg", "sect", "shy", "sup1", "sup2", "sup3", "szlig", "thorn", "times", "uacute", "ucirc", "ugrave", "uml",
	"uuml", "yacute", "yen", "yuml")

// jpFindBasePrefix 对应 Entities.findPrefix：输入的最长 base 实体名前缀。
func jpFindBasePrefix(input string) string {
	for n := len(input); n > 0; n-- {
		if jpBaseEntities[input[:n]] {
			return input[:n]
		}
	}
	return ""
}

// ========== Token ==========

type jpTokType uint8

const (
	jtDoctype jpTokType = iota
	jtStart
	jtEnd
	jtComment
	jtChar
	jtEOF
)

// jpBuf 对应 TokenData：has 区分「没有数据」与「空串」。
type jpBuf struct {
	has bool
	buf []byte
}

func (d *jpBuf) reset()                { d.has, d.buf = false, d.buf[:0] }
func (d *jpBuf) set(s string)          { d.has, d.buf = true, append(d.buf[:0], s...) }
func (d *jpBuf) appendStr(s string)    { d.has = true; d.buf = append(d.buf, s...) }
func (d *jpBuf) appendRune(r rune)     { d.has = true; d.buf = append(d.buf, string(r)...) }
func (d *jpBuf) appendCP(cp int)       { d.has = true; d.buf = append(d.buf, jpCodePointString(cp)...) }
func (d *jpBuf) val() string           { return string(d.buf) }
func (d *jpBuf) isEmpty() bool         { return len(d.buf) == 0 }
func (d *jpBuf) replaceNul(to string)  { d.buf = []byte(strings.ReplaceAll(string(d.buf), "\x00", to)) }
func (d *jpBuf) hasData() (ok bool)    { return d.has }
func jpReplaceNul(s string) string     { return strings.ReplaceAll(s, "\x00", "\uFFFD") }
func jpMaxAttributes() int             { return 512 }
func (t *jpToken) isStartTag() bool    { return t.typ == jtStart }
func (t *jpToken) isEndTag() bool      { return t.typ == jtEnd }
func (t *jpToken) isCharacter() bool   { return t.typ == jtChar }
func (t *jpToken) isComment() bool     { return t.typ == jtComment }
func (t *jpToken) isDoctype() bool     { return t.typ == jtDoctype }
func (t *jpToken) isEOF() bool         { return t.typ == jtEOF }
func (t *jpToken) charData() string    { return t.data.val() }
func (t *jpToken) hasAttributes() bool { return t.attrList }
func (t *jpToken) normalName() string  { return t.norm }

type jpToken struct {
	typ jpTokType

	// 标签：name 为标签名（保留输入大小写），norm 为小写名
	name        jpBuf
	norm        string
	selfClosing bool
	attrs       []jpAttr
	attrList    bool // 对应 Java attributes != null
	attrName    jpBuf
	attrValue   jpBuf
	emptyAttrV  bool

	// 字符、注释（含处理指令）
	data    jpBuf
	hasNull bool
	isCData bool
	bogus   bool
	isPI    bool
	target  jpBuf

	// doctype
	dtName      jpBuf
	pubSys      string
	pubID       jpBuf
	sysID       jpBuf
	forceQuirks bool
}

func (t *jpToken) setName(name string) *jpToken {
	t.name.set(name)
	t.norm = jpLower(name)
	return t
}

func (t *jpToken) appendTagName(s string) {
	t.name.appendStr(jpReplaceNul(s))
	t.norm = jpLower(t.name.val())
}

func (t *jpToken) resetPendingAttr() {
	t.attrName.reset()
	t.attrValue.reset()
	t.emptyAttrV = false
}

// newAttribute 对应 Token.Tag#newAttribute：结算上一个待定属性（总数不超过 512，同名属性由建元素时去重）。
func (t *jpToken) newAttribute() {
	t.attrList = true
	if t.attrName.has && len(t.attrs) < jpMaxAttributes() {
		if name := t.attrName.val(); name != "" {
			a := jpAttr{key: name}
			if t.attrValue.has {
				a.val, a.hasVal = t.attrValue.val(), true
			} else if t.emptyAttrV {
				a.hasVal = true
			}
			t.attrs = append(t.attrs, a)
		}
	}
	t.resetPendingAttr()
}

func (t *jpToken) finaliseTag() {
	if t.attrName.has {
		t.newAttribute()
	}
}

func (t *jpToken) hasAttrIgnoreCase(key string) bool {
	for _, a := range t.attrs {
		if jpEqualFold(a.key, key) {
			return true
		}
	}
	return false
}

// attrGet 对应 Attributes.get(key)：区分大小写，null 值按空串。
func (t *jpToken) attrGet(key string) string {
	for _, a := range t.attrs {
		if a.key == key {
			return a.val
		}
	}
	return ""
}

func (t *jpToken) normalizeNulls(replace bool) {
	if !t.hasNull {
		return
	}
	s := t.data.val()
	if replace {
		s = strings.ReplaceAll(s, "\x00", "\uFFFD")
	} else {
		s = strings.ReplaceAll(s, "\x00", "")
	}
	t.data.set(s)
	t.hasNull = false
}

func (t *jpToken) resetChar() {
	t.data.reset()
	t.hasNull = false
	t.isCData = false
}

func jpStartToken(name string) *jpToken {
	return (&jpToken{typ: jtStart}).setName(name)
}

func jpEndToken(name string) *jpToken {
	return (&jpToken{typ: jtEnd}).setName(name)
}

// ========== Tokeniser ==========

type jpTS uint8

const (
	tsData jpTS = iota
	tsDataWhitespace
	tsCharRefInData
	tsRcdata
	tsCharRefInRcdata
	tsRawtext
	tsScriptData
	tsPlaintext
	tsTagOpen
	tsEndTagOpen
	tsTagName
	tsRcdataLt
	tsRcdataEndTagOpen
	tsRcdataEndTagName
	tsRawtextLt
	tsRawtextEndTagOpen
	tsRawtextEndTagName
	tsScriptLt
	tsScriptEndTagOpen
	tsScriptEndTagName
	tsScriptEscapeStart
	tsScriptEscapeStartDash
	tsScriptEscaped
	tsScriptEscapedDash
	tsScriptEscapedDashDash
	tsScriptEscapedLt
	tsScriptEscapedEndTagOpen
	tsScriptEscapedEndTagName
	tsScriptDoubleEscapeStart
	tsScriptDoubleEscaped
	tsScriptDoubleEscapedDash
	tsScriptDoubleEscapedDashDash
	tsScriptDoubleEscapedLt
	tsScriptDoubleEscapeEnd
	tsBeforeAttrName
	tsAttrName
	tsAfterAttrName
	tsBeforeAttrValue
	tsAttrValueDouble
	tsAttrValueSingle
	tsAttrValueUnquoted
	tsAfterAttrValueQuoted
	tsSelfClosing
	tsBogusComment
	tsMarkupDeclOpen
	tsPIOpen
	tsPITarget
	tsAfterPITarget
	tsPIData
	tsPIQuestionable
	tsCommentStart
	tsCommentStartDash
	tsComment
	tsCommentEndDash
	tsCommentEnd
	tsCommentEndBang
	tsDoctype
	tsBeforeDoctypeName
	tsDoctypeName
	tsAfterDoctypeName
	tsAfterDoctypePublicKeyword
	tsBeforeDoctypePublicID
	tsDoctypePublicIDDouble
	tsDoctypePublicIDSingle
	tsAfterDoctypePublicID
	tsBetweenPubAndSys
	tsAfterDoctypeSystemKeyword
	tsBeforeDoctypeSystemID
	tsDoctypeSystemIDDouble
	tsDoctypeSystemIDSingle
	tsAfterDoctypeSystemID
	tsBogusDoctype
	tsCdataSection
)

const (
	jpEOF  rune = 0xFFFF // CharacterReader.EOF：输入里真有 U+FFFF 时同样被当作 EOF
	jpNUL  rune = 0
	jpRepl rune = 0xFFFD
)

// win1252 对应 Tokeniser.win1252Extensions（0x80 起 32 项）。
var jpWin1252 = [32]int{
	0x20AC, 0x0081, 0x201A, 0x0192, 0x201E, 0x2026, 0x2020, 0x2021,
	0x02C6, 0x2030, 0x0160, 0x2039, 0x0152, 0x008D, 0x017D, 0x008F,
	0x0090, 0x2018, 0x2019, 0x201C, 0x201D, 0x2022, 0x2013, 0x2014,
	0x02DC, 0x2122, 0x0161, 0x203A, 0x0153, 0x009D, 0x017E, 0x0178,
}

type jpTokenizer struct {
	in  []rune
	pos int

	state          jpTS
	emitPending    *jpToken
	charPending    *jpToken
	tagPending     *jpToken
	commentPending *jpToken
	doctypePending *jpToken
	piPending      *jpToken
	lastStartTag   string
	hasLastStart   bool
	dataBuffer     jpBuf
	tb             *jpBuilder
}

func newJpTokenizer(input string, tb *jpBuilder) *jpTokenizer {
	return &jpTokenizer{
		in:          []rune(input),
		tb:          tb,
		charPending: &jpToken{typ: jtChar},
	}
}

// ----- CharacterReader -----

func (t *jpTokenizer) isEmpty() bool { return t.pos >= len(t.in) }

func (t *jpTokenizer) cur() rune {
	if t.pos >= len(t.in) || t.pos < 0 {
		return jpEOF
	}
	return t.in[t.pos]
}

func (t *jpTokenizer) consume() rune {
	c := t.cur()
	t.pos++
	return c
}

func (t *jpTokenizer) unconsume() { t.pos-- }
func (t *jpTokenizer) advance()   { t.pos++ }

func (t *jpTokenizer) matches(c rune) bool { return !t.isEmpty() && t.in[t.pos] == c }

func (t *jpTokenizer) matchesAny(cs ...rune) bool {
	if t.isEmpty() {
		return false
	}
	c := t.in[t.pos]
	for _, x := range cs {
		if x == c {
			return true
		}
	}
	return false
}

func jpIsAlpha(c rune) bool { return c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' }
func jpIsDigit(c rune) bool { return c >= '0' && c <= '9' }
func jpIsHex(c rune) bool {
	return jpIsDigit(c) || c >= 'a' && c <= 'f' || c >= 'A' && c <= 'F'
}

func (t *jpTokenizer) matchesAsciiAlpha() bool { return !t.isEmpty() && jpIsAlpha(t.in[t.pos]) }
func (t *jpTokenizer) matchesDigit() bool      { return !t.isEmpty() && jpIsDigit(t.in[t.pos]) }

func (t *jpTokenizer) matchesSeq(seq string, fold bool) bool {
	i := t.pos
	for _, c := range seq {
		if i >= len(t.in) {
			return false
		}
		x := t.in[i]
		if x != c {
			if !fold {
				return false
			}
			if x >= 'A' && x <= 'Z' {
				x += 'a' - 'A'
			}
			if c >= 'A' && c <= 'Z' {
				c += 'a' - 'A'
			}
			if x != c {
				return false
			}
		}
		i++
	}
	return true
}

func (t *jpTokenizer) matchConsume(seq string) bool {
	if t.matchesSeq(seq, false) {
		t.pos += len([]rune(seq))
		return true
	}
	return false
}

func (t *jpTokenizer) matchConsumeIgnoreCase(seq string) bool {
	if t.matchesSeq(seq, true) {
		t.pos += len([]rune(seq))
		return true
	}
	return false
}

// consumeWhile 读取满足条件的连续字符。
func (t *jpTokenizer) consumeWhile(f func(rune) bool) string {
	start := t.pos
	p := start
	for p < len(t.in) && f(t.in[p]) {
		p++
	}
	return t.take(start, p)
}

func (t *jpTokenizer) take(start, p int) string {
	if p > start {
		t.pos = p
		return string(t.in[start:p])
	}
	t.pos = p
	return ""
}

func (t *jpTokenizer) consumeToAny(cs ...rune) string {
	return t.consumeWhile(func(c rune) bool {
		for _, x := range cs {
			if x == c {
				return false
			}
		}
		return true
	})
}

func (t *jpTokenizer) consumeData() string { return t.consumeToAny('&', '<', jpNUL) }

func (t *jpTokenizer) consumeTagName() string {
	return t.consumeWhile(func(c rune) bool {
		switch c {
		case '\t', '\n', '\r', '\f', ' ', '/', '>':
			return false
		}
		return true
	})
}

func (t *jpTokenizer) consumeLetterSequence() string { return t.consumeWhile(jpIsAlpha) }

func (t *jpTokenizer) consumeLetterThenDigitSequence() string {
	start := t.pos
	p := start
	for p < len(t.in) && jpIsAlpha(t.in[p]) {
		p++
	}
	for p < len(t.in) && jpIsDigit(t.in[p]) {
		p++
	}
	return t.take(start, p)
}

// ----- Tokeniser 本体 -----

func (t *jpTokenizer) transition(s jpTS) { t.state = s }

func (t *jpTokenizer) advanceTransition(s jpTS) {
	t.state = s
	t.pos++
}

// read 对应 Tokeniser#read：返回下一个令牌；排队的标记要等已缓冲的文本先返回。
func (t *jpTokenizer) read() *jpToken {
	for t.emitPending == nil {
		t.step()
	}
	token := t.emitPending
	if token != t.charPending && t.charPending.data.has {
		return t.charPending
	}
	t.emitPending = nil
	return token
}

// readWhitespace 对应 Tokeniser#readWhitespace：先把前导空白单独作为一个字符令牌。
func (t *jpTokenizer) readWhitespace() *jpToken {
	if t.state == tsData && t.emitPending == nil {
		t.transition(tsDataWhitespace)
	}
	return t.read()
}

func (t *jpTokenizer) emitCharacters() {
	t.emitPending = t.charPending
}

func (t *jpTokenizer) emitToken(tok *jpToken) {
	t.emitPending = tok
	if tok.typ == jtStart {
		t.lastStartTag, t.hasLastStart = tok.norm, true
	}
}

func (t *jpTokenizer) emitStr(s string) {
	if s == "" {
		return
	}
	t.charPending.data.appendStr(s)
}

func (t *jpTokenizer) emitRune(c rune) {
	t.charPending.data.appendRune(c)
	if c == jpNUL {
		t.charPending.hasNull = true
	}
}

func (t *jpTokenizer) emitCPs(cps []int) {
	if cps[0] == 0 {
		t.charPending.hasNull = true
	}
	for _, cp := range cps {
		t.charPending.data.appendCP(cp)
	}
}

func (t *jpTokenizer) emitTagPending() {
	t.tagPending.finaliseTag()
	t.emitToken(t.tagPending)
}

func (t *jpTokenizer) createTagPending(start bool) {
	if start {
		t.tagPending = &jpToken{typ: jtStart}
	} else {
		t.tagPending = &jpToken{typ: jtEnd}
	}
}

func (t *jpTokenizer) createCommentPending() { t.commentPending = &jpToken{typ: jtComment} }
func (t *jpTokenizer) createBogusCommentPending() {
	t.commentPending = &jpToken{typ: jtComment, bogus: true}
}
func (t *jpTokenizer) emitCommentPending()   { t.emitToken(t.commentPending) }
func (t *jpTokenizer) createDoctypePending() { t.doctypePending = &jpToken{typ: jtDoctype} }
func (t *jpTokenizer) emitDoctypePending()   { t.emitToken(t.doctypePending) }
func (t *jpTokenizer) createPiPending()      { t.piPending = &jpToken{typ: jtComment, isPI: true} }
func (t *jpTokenizer) emitPiPending()        { t.emitToken(t.piPending) }
func (t *jpTokenizer) emitEOF()              { t.emitToken(&jpToken{typ: jtEOF}) }
func (t *jpTokenizer) createTempBuffer()     { t.dataBuffer.reset() }

func (t *jpTokenizer) isCdataAllowed() bool {
	return t.tb.hasCurrentElement() && t.tb.currentElNs() != jpNsHTML
}

func (t *jpTokenizer) isAppropriateEndTagToken() bool {
	return t.hasLastStart && t.tagPending.norm == t.lastStartTag
}

func (t *jpTokenizer) isAppropriateEndTagPrefix(next rune) bool {
	if !t.hasLastStart {
		return false
	}
	cand := t.tagPending.norm
	n := len(cand)
	if next >= 'A' && next <= 'Z' {
		next += 'a' - 'A'
	}
	return n < len(t.lastStartTag) && strings.HasPrefix(t.lastStartTag, cand) && rune(t.lastStartTag[n]) == next
}

// ignoreLeadingLf 对应 Tokeniser#ignoreLeadingLf：吞掉 pre、listing、textarea 开始标签后的第一个换行（含解码为 LF 的引用）。
func (t *jpTokenizer) ignoreLeadingLf() {
	switch {
	case t.matches('\r') || t.matches('\n'):
		if t.consume() == '\r' {
			t.matchConsume("\n")
		}
	case t.matches('&'):
		cps := t.peekCharRef()
		if len(cps) != 1 || cps[0] != '\n' {
			return
		}
		t.advance()
		t.charRef(0, false)
	}
}

// peekCharRef 在当前 '&' 处试探字符引用，不移动位置。
func (t *jpTokenizer) peekCharRef() []int {
	saved := t.pos
	t.pos++
	cps := t.charRef(0, false)
	t.pos = saved
	return cps
}

func (t *jpTokenizer) isWhitespaceReference() bool {
	cps := t.peekCharRef()
	if cps == nil {
		return false
	}
	for _, cp := range cps {
		if !jpIsWS(rune(cp)) {
			return false
		}
	}
	return true
}

// charRef 对应 Tokeniser#consumeCharacterReference：调用时 '&' 已经消费；
// 成功返回解码出的 1 或 2 个码点，失败返回 nil 并回到 '&' 之后。
func (t *jpTokenizer) charRef(additional rune, inAttribute bool) []int {
	if t.isEmpty() {
		return nil
	}
	if additional != 0 && additional == t.cur() {
		return nil
	}
	if t.matchesAny('\t', '\n', '\r', '\f', ' ', '<', '&') {
		return nil
	}
	mark := t.pos
	if t.matchConsume("#") {
		hex := t.matchConsumeIgnoreCase("X")
		var numRef string
		base := 10
		if hex {
			numRef, base = t.consumeWhile(jpIsHex), 16
		} else {
			numRef = t.consumeWhile(jpIsDigit)
		}
		if numRef == "" {
			t.pos = mark
			return nil
		}
		t.matchConsume(";")
		val, ok := jpParseInt(numRef, base)
		if !ok || val > 0x10FFFF || val == 0 {
			return []int{int(jpRepl)}
		}
		if val >= 0x80 && val < 0x80+len(jpWin1252) {
			val = jpWin1252[val-0x80]
		}
		return []int{val}
	}
	nameRef := t.consumeLetterThenDigitSequence()
	looksLegit := t.matches(';')
	found := jpBaseEntities[nameRef]
	var cps string
	if !found {
		if s, ok := jpEntityCodepoints(nameRef); ok && looksLegit {
			found, cps = true, s
		}
	}
	if !found {
		t.pos = mark
		if inAttribute {
			return nil
		}
		prefix := jpFindBasePrefix(nameRef)
		if prefix == "" {
			return nil
		}
		t.matchConsume(prefix)
		nameRef = prefix
	}
	if inAttribute && (t.matchesAsciiAlpha() || t.matchesDigit() || t.matches('=')) {
		t.pos = mark
		return nil
	}
	t.matchConsume(";")
	if cps == "" {
		cps, _ = jpEntityCodepoints(nameRef)
	}
	var out []int
	for _, r := range cps {
		out = append(out, int(r))
	}
	return out
}

// jpParseInt 对应 Integer.valueOf(s, base)：溢出视为无效。
func jpParseInt(s string, base int) (int, bool) {
	v := 0
	for _, c := range s {
		var d int
		switch {
		case c >= '0' && c <= '9':
			d = int(c - '0')
		case c >= 'a' && c <= 'f':
			d = int(c-'a') + 10
		default:
			d = int(c-'A') + 10
		}
		v = v*base + d
		if v > 0x7FFFFFFF {
			return 0, false
		}
	}
	return v, true
}

func (t *jpTokenizer) readCharRef(next jpTS) {
	if c := t.charRef(0, false); c == nil {
		t.emitRune('&')
	} else {
		t.emitCPs(c)
	}
	t.transition(next)
}

func (t *jpTokenizer) readRawData(current, adv jpTS) {
	switch c := t.cur(); c {
	case '<':
		t.advanceTransition(adv)
	case jpNUL:
		t.advance()
		t.emitRune(jpRepl)
	case jpEOF:
		t.emitEOF()
	default:
		t.emitStr(t.consumeToAny('<', jpNUL))
	}
	_ = current
}

func (t *jpTokenizer) readEndTag(endTagNameState, textState jpTS) {
	if t.matchesAsciiAlpha() {
		t.createTagPending(false)
		t.transition(endTagNameState)
	} else {
		t.emitStr("</")
		t.transition(textState)
	}
}

func jpIsCustomEndTagNameChar(c rune) bool {
	return c != '<' && c != '/' && c != '>' && !jpIsWS(c)
}

func (t *jpTokenizer) handleDataEndTag(elseTransition jpTS) {
	if t.matchesAsciiAlpha() {
		t.tagPending.appendTagName(t.consumeLetterSequence())
		return
	}
	if !t.isEmpty() {
		c := t.cur()
		if jpIsCustomEndTagNameChar(c) && t.isAppropriateEndTagPrefix(c) {
			t.advance()
			t.tagPending.appendTagName(string(c))
			return
		}
	}
	if t.isAppropriateEndTagToken() && !t.isEmpty() {
		switch t.cur() {
		case '\t', '\n', '\r', '\f', ' ':
			t.advance()
			t.transition(tsBeforeAttrName)
			return
		case '/':
			t.advance()
			t.transition(tsSelfClosing)
			return
		case '>':
			t.advance()
			t.emitTagPending()
			t.transition(tsData)
			return
		}
	}
	t.emitStr("</")
	t.emitStr(t.tagPending.name.val())
	t.transition(elseTransition)
}

func (t *jpTokenizer) handleDataDoubleEscapeTag(primary, fallback jpTS) {
	if t.matchesAsciiAlpha() {
		name := t.consumeLetterSequence()
		t.dataBuffer.appendStr(jpLower(name))
		t.emitStr(name)
		return
	}
	c := t.consume()
	switch c {
	case '\t', '\n', '\r', '\f', ' ', '/', '>':
		if t.dataBuffer.val() == "script" {
			t.transition(primary)
		} else {
			t.transition(fallback)
		}
		t.emitRune(c)
	default:
		t.unconsume()
		t.transition(fallback)
	}
}

func jpIsHTMLPITargetChar(c rune) bool {
	return c >= 'A' && c <= 'Z' || c >= 'a' && c <= 'z' || c >= '0' && c <= '9' || c == '-' || c == '_'
}

// step 执行当前状态的一次读取，对应 TokeniserState#read。
func (t *jpTokenizer) step() {
	switch t.state {
	case tsData:
		switch c := t.cur(); c {
		case '&':
			t.advanceTransition(tsCharRefInData)
		case '<':
			t.advanceTransition(tsTagOpen)
		case jpNUL:
			t.emitRune(t.consume())
		case jpEOF:
			t.emitEOF()
		default:
			t.emitStr(t.consumeData())
		}
	case tsDataWhitespace:
		c := t.cur()
		if jpIsWS(c) {
			t.emitStr(t.consumeWhile(jpIsWS))
		} else if c == '&' && t.isWhitespaceReference() {
			t.advance()
			t.emitCPs(t.charRef(0, false))
		} else {
			t.transition(tsData)
			if c != jpNUL && t.charPending.data.has {
				t.emitCharacters()
			}
		}
	case tsCharRefInData:
		t.readCharRef(tsData)
	case tsRcdata:
		switch c := t.cur(); c {
		case '&':
			t.advanceTransition(tsCharRefInRcdata)
		case '<':
			t.advanceTransition(tsRcdataLt)
		case jpNUL:
			t.advance()
			t.emitRune(jpRepl)
		case jpEOF:
			t.emitEOF()
		default:
			t.emitStr(t.consumeData())
		}
	case tsCharRefInRcdata:
		t.readCharRef(tsRcdata)
	case tsRawtext:
		t.readRawData(tsRawtext, tsRawtextLt)
	case tsScriptData:
		t.readRawData(tsScriptData, tsScriptLt)
	case tsPlaintext:
		switch c := t.cur(); c {
		case jpNUL:
			t.advance()
			t.emitRune(jpRepl)
		case jpEOF:
			t.emitEOF()
		default:
			t.emitStr(t.consumeToAny(jpNUL))
		}
	case tsTagOpen:
		switch t.cur() {
		case '!':
			t.advanceTransition(tsMarkupDeclOpen)
		case '/':
			t.advanceTransition(tsEndTagOpen)
		case '?':
			t.advanceTransition(tsPIOpen)
		default:
			if t.matchesAsciiAlpha() {
				t.createTagPending(true)
				t.transition(tsTagName)
			} else {
				t.emitRune('<')
				t.transition(tsData)
			}
		}
	case tsEndTagOpen:
		switch {
		case t.isEmpty():
			t.emitStr("</")
			t.transition(tsData)
		case t.matchesAsciiAlpha():
			t.createTagPending(false)
			t.transition(tsTagName)
		case t.matches('>'):
			t.advanceTransition(tsData)
		default:
			t.createBogusCommentPending()
			t.transition(tsBogusComment)
		}
	case tsTagName:
		t.tagPending.appendTagName(t.consumeTagName())
		switch c := t.consume(); c {
		case '\t', '\n', '\r', '\f', ' ':
			t.transition(tsBeforeAttrName)
		case '/':
			t.transition(tsSelfClosing)
		case '>':
			t.emitTagPending()
			t.transition(tsData)
		case jpNUL:
			t.tagPending.appendTagName("\uFFFD")
		case jpEOF:
			t.transition(tsData)
		default:
			t.tagPending.appendTagName(string(c))
		}
	case tsRcdataLt:
		if t.matches('/') {
			t.advanceTransition(tsRcdataEndTagOpen)
		} else {
			t.emitRune('<')
			t.transition(tsRcdata)
		}
	case tsRcdataEndTagOpen:
		t.readEndTag(tsRcdataEndTagName, tsRcdata)
	case tsRcdataEndTagName:
		t.handleDataEndTag(tsRcdata)
	case tsRawtextLt:
		if t.matches('/') {
			t.advanceTransition(tsRawtextEndTagOpen)
		} else {
			t.emitRune('<')
			t.transition(tsRawtext)
		}
	case tsRawtextEndTagOpen:
		t.readEndTag(tsRawtextEndTagName, tsRawtext)
	case tsRawtextEndTagName:
		t.handleDataEndTag(tsRawtext)
	case tsScriptLt:
		switch t.cur() {
		case '/':
			t.advance()
			t.transition(tsScriptEndTagOpen)
		case '!':
			t.advance()
			t.emitStr("<!")
			t.transition(tsScriptEscapeStart)
		default:
			t.emitRune('<')
			t.transition(tsScriptData)
		}
	case tsScriptEndTagOpen:
		t.readEndTag(tsScriptEndTagName, tsScriptData)
	case tsScriptEndTagName:
		t.handleDataEndTag(tsScriptData)
	case tsScriptEscapeStart:
		if t.matches('-') {
			t.emitRune('-')
			t.advanceTransition(tsScriptEscapeStartDash)
		} else {
			t.transition(tsScriptData)
		}
	case tsScriptEscapeStartDash:
		if t.matches('-') {
			t.emitRune('-')
			t.advanceTransition(tsScriptEscapedDashDash)
		} else {
			t.transition(tsScriptData)
		}
	case tsScriptEscaped:
		if t.isEmpty() {
			t.transition(tsData)
			return
		}
		switch t.cur() {
		case '-':
			t.emitRune('-')
			t.advanceTransition(tsScriptEscapedDash)
		case '<':
			t.advanceTransition(tsScriptEscapedLt)
		case jpNUL:
			t.advance()
			t.emitRune(jpRepl)
		default:
			t.emitStr(t.consumeToAny('-', '<', jpNUL))
		}
	case tsScriptEscapedDash:
		if t.isEmpty() {
			t.transition(tsData)
			return
		}
		switch c := t.consume(); c {
		case '-':
			t.emitRune(c)
			t.transition(tsScriptEscapedDashDash)
		case '<':
			t.transition(tsScriptEscapedLt)
		case jpNUL:
			t.emitRune(jpRepl)
			t.transition(tsScriptEscaped)
		default:
			t.emitRune(c)
			t.transition(tsScriptEscaped)
		}
	case tsScriptEscapedDashDash:
		if t.isEmpty() {
			t.transition(tsData)
			return
		}
		switch c := t.consume(); c {
		case '-':
			t.emitRune(c)
		case '<':
			t.transition(tsScriptEscapedLt)
		case '>':
			t.emitRune(c)
			t.transition(tsScriptData)
		case jpNUL:
			t.emitRune(jpRepl)
			t.transition(tsScriptEscaped)
		default:
			t.emitRune(c)
			t.transition(tsScriptEscaped)
		}
	case tsScriptEscapedLt:
		switch {
		case t.matchesAsciiAlpha():
			t.createTempBuffer()
			t.dataBuffer.appendStr(jpLower(string(t.cur())))
			t.emitRune('<')
			t.emitRune(t.cur())
			t.advanceTransition(tsScriptDoubleEscapeStart)
		case t.matches('/'):
			t.advanceTransition(tsScriptEscapedEndTagOpen)
		default:
			t.emitRune('<')
			t.transition(tsScriptEscaped)
		}
	case tsScriptEscapedEndTagOpen:
		t.readEndTag(tsScriptEscapedEndTagName, tsScriptEscaped)
	case tsScriptEscapedEndTagName:
		t.handleDataEndTag(tsScriptEscaped)
	case tsScriptDoubleEscapeStart:
		t.handleDataDoubleEscapeTag(tsScriptDoubleEscaped, tsScriptEscaped)
	case tsScriptDoubleEscaped:
		switch c := t.cur(); c {
		case '-':
			t.emitRune(c)
			t.advanceTransition(tsScriptDoubleEscapedDash)
		case '<':
			t.emitRune(c)
			t.advanceTransition(tsScriptDoubleEscapedLt)
		case jpNUL:
			t.advance()
			t.emitRune(jpRepl)
		case jpEOF:
			t.transition(tsData)
		default:
			t.emitStr(t.consumeToAny('-', '<', jpNUL))
		}
	case tsScriptDoubleEscapedDash:
		switch c := t.consume(); c {
		case '-':
			t.emitRune(c)
			t.transition(tsScriptDoubleEscapedDashDash)
		case '<':
			t.emitRune(c)
			t.transition(tsScriptDoubleEscapedLt)
		case jpNUL:
			t.emitRune(jpRepl)
			t.transition(tsScriptDoubleEscaped)
		case jpEOF:
			t.transition(tsData)
		default:
			t.emitRune(c)
			t.transition(tsScriptDoubleEscaped)
		}
	case tsScriptDoubleEscapedDashDash:
		switch c := t.consume(); c {
		case '-':
			t.emitRune(c)
		case '<':
			t.emitRune(c)
			t.transition(tsScriptDoubleEscapedLt)
		case '>':
			t.emitRune(c)
			t.transition(tsScriptData)
		case jpNUL:
			t.emitRune(jpRepl)
			t.transition(tsScriptDoubleEscaped)
		case jpEOF:
			t.transition(tsData)
		default:
			t.emitRune(c)
			t.transition(tsScriptDoubleEscaped)
		}
	case tsScriptDoubleEscapedLt:
		if t.matches('/') {
			t.emitRune('/')
			t.createTempBuffer()
			t.advanceTransition(tsScriptDoubleEscapeEnd)
		} else {
			t.transition(tsScriptDoubleEscaped)
		}
	case tsScriptDoubleEscapeEnd:
		t.handleDataDoubleEscapeTag(tsScriptEscaped, tsScriptDoubleEscaped)
	case tsBeforeAttrName:
		switch c := t.consume(); c {
		case '\t', '\n', '\r', '\f', ' ':
		case '/':
			t.transition(tsSelfClosing)
		case '>':
			t.emitTagPending()
			t.transition(tsData)
		case jpNUL:
			t.unconsume()
			t.tagPending.newAttribute()
			t.transition(tsAttrName)
		case jpEOF:
			t.transition(tsData)
		case '"', '\'', '=':
			t.tagPending.newAttribute()
			t.tagPending.attrName.appendRune(c)
			t.transition(tsAttrName)
		default:
			t.tagPending.newAttribute()
			t.unconsume()
			t.transition(tsAttrName)
		}
	case tsAttrName:
		name := t.consumeWhile(func(c rune) bool {
			switch c {
			case '\t', '\n', '\f', '\r', ' ', '"', '\'', '/', '<', '=', '>', '?':
				return false
			}
			return true
		})
		t.tagPending.attrName.appendStr(jpReplaceNul(name))
		switch c := t.consume(); c {
		case '\t', '\n', '\r', '\f', ' ':
			t.transition(tsAfterAttrName)
		case '/':
			t.transition(tsSelfClosing)
		case '=':
			t.transition(tsBeforeAttrValue)
		case '>':
			t.emitTagPending()
			t.transition(tsData)
		case jpEOF:
			t.transition(tsData)
		default: // " ' < ? 以及其它：并入属性名
			t.tagPending.attrName.appendRune(c)
		}
	case tsAfterAttrName:
		switch c := t.consume(); c {
		case '\t', '\n', '\r', '\f', ' ':
		case '/':
			t.transition(tsSelfClosing)
		case '=':
			t.transition(tsBeforeAttrValue)
		case '>':
			t.emitTagPending()
			t.transition(tsData)
		case jpNUL:
			t.tagPending.attrName.appendRune(jpRepl)
			t.transition(tsAttrName)
		case jpEOF:
			t.transition(tsData)
		case '"', '\'', '<':
			t.tagPending.newAttribute()
			t.tagPending.attrName.appendRune(c)
			t.transition(tsAttrName)
		default:
			t.tagPending.newAttribute()
			t.unconsume()
			t.transition(tsAttrName)
		}
	case tsBeforeAttrValue:
		switch c := t.cur(); c {
		case '\t', '\n', '\r', '\f', ' ':
			t.advance()
		case '"':
			t.advance()
			t.transition(tsAttrValueDouble)
		case '\'':
			t.advance()
			t.transition(tsAttrValueSingle)
		case jpEOF:
			t.emitEOF()
			t.transition(tsData)
		case '>':
			t.advance()
			t.emitTagPending()
			t.transition(tsData)
		default:
			t.transition(tsAttrValueUnquoted)
		}
	case tsAttrValueDouble:
		t.quotedAttrValue('"', tsAttrValueDouble)
	case tsAttrValueSingle:
		t.quotedAttrValue('\'', tsAttrValueSingle)
	case tsAttrValueUnquoted:
		if v := t.consumeWhile(func(c rune) bool {
			switch c {
			case jpNUL, '\t', '\n', '\f', '\r', ' ', '"', '&', '\'', '<', '=', '>', '`':
				return false
			}
			return true
		}); v != "" {
			t.tagPending.attrValue.appendStr(v)
		}
		switch c := t.consume(); c {
		case '\t', '\n', '\r', '\f', ' ':
			t.transition(tsBeforeAttrName)
		case '&':
			if ref := t.charRef('>', true); ref != nil {
				t.appendAttrCPs(ref)
			} else {
				t.tagPending.attrValue.appendRune('&')
			}
		case '>':
			t.emitTagPending()
			t.transition(tsData)
		case jpNUL:
			t.tagPending.attrValue.appendRune(jpRepl)
		case jpEOF:
			t.transition(tsData)
		default:
			t.tagPending.attrValue.appendRune(c)
		}
	case tsAfterAttrValueQuoted:
		switch c := t.consume(); c {
		case '\t', '\n', '\r', '\f', ' ':
			t.transition(tsBeforeAttrName)
		case '/':
			t.transition(tsSelfClosing)
		case '>':
			t.emitTagPending()
			t.transition(tsData)
		case jpEOF:
			t.transition(tsData)
		default:
			t.unconsume()
			t.transition(tsBeforeAttrName)
		}
	case tsSelfClosing:
		switch t.consume() {
		case '>':
			t.tagPending.selfClosing = true
			t.emitTagPending()
			t.transition(tsData)
		case jpEOF:
			t.transition(tsData)
		default:
			t.unconsume()
			t.transition(tsBeforeAttrName)
		}
	case tsBogusComment:
		t.commentPending.data.appendStr(t.consumeToAny('>', jpNUL))
		if t.cur() == jpNUL {
			t.advance()
			t.commentPending.data.appendRune(jpRepl)
			return
		}
		if next := t.cur(); next == '>' || next == jpEOF {
			t.consume()
			t.emitCommentPending()
			t.transition(tsData)
		}
	case tsMarkupDeclOpen:
		switch {
		case t.matchConsume("--"):
			t.createCommentPending()
			t.transition(tsCommentStart)
		case t.matchConsumeIgnoreCase("DOCTYPE"):
			t.transition(tsDoctype)
		case t.matchConsume("[CDATA["):
			if t.isCdataAllowed() {
				t.createTempBuffer()
				t.transition(tsCdataSection)
			} else {
				t.createBogusCommentPending()
				t.commentPending.data.appendStr("[CDATA[")
				t.transition(tsBogusComment)
			}
		default:
			t.createBogusCommentPending()
			t.transition(tsBogusComment)
		}
	case tsPIOpen:
		switch {
		case t.matchesAsciiAlpha() || t.matches('_'):
			t.createPiPending()
			t.transition(tsPITarget)
		case t.isEmpty():
			t.emitEOF()
		default:
			t.createBogusCommentPending()
			t.commentPending.data.appendRune('?')
			t.transition(tsBogusComment)
		}
	case tsPITarget:
		c := t.cur()
		switch {
		case jpIsWS(c) || c == '?' || c == '>':
			target := t.piPending.target.val()
			if jpEqualFold(target, "xml") || jpEqualFold(target, "xml-stylesheet") {
				t.createBogusCommentPending()
				t.commentPending.data.appendStr("?" + target)
				t.transition(tsBogusComment)
			} else {
				t.transition(tsAfterPITarget)
			}
		case t.isEmpty():
			t.emitEOF()
		case jpIsHTMLPITargetChar(c):
			t.piPending.target.appendRune(t.consume())
		default:
			t.createBogusCommentPending()
			t.commentPending.data.appendStr("?" + t.piPending.target.val())
			t.transition(tsBogusComment)
		}
	case tsAfterPITarget:
		if c := t.cur(); jpIsWS(c) {
			t.advance()
		} else {
			t.transition(tsPIData)
		}
	case tsPIData:
		c := t.cur()
		switch {
		case c == '?':
			t.advance()
			t.transition(tsPIQuestionable)
		case c == '>':
			t.advance()
			t.transition(tsData)
			t.emitPiPending()
		case t.isEmpty():
			t.emitEOF()
		default:
			t.piPending.data.appendRune(t.consume())
		}
	case tsPIQuestionable:
		switch {
		case t.matches('>'):
			t.advance()
			t.transition(tsData)
			t.emitPiPending()
		case t.isEmpty():
			t.emitEOF()
		default:
			t.piPending.data.appendRune('?')
			t.transition(tsPIData)
		}
	case tsCommentStart:
		switch c := t.consume(); c {
		case '-':
			t.transition(tsCommentStartDash)
		case jpNUL:
			t.commentPending.data.appendRune(jpRepl)
			t.transition(tsComment)
		case '>':
			t.emitCommentPending()
			t.transition(tsData)
		case jpEOF:
			t.emitCommentPending()
			t.transition(tsData)
		default:
			t.unconsume()
			t.transition(tsComment)
		}
	case tsCommentStartDash:
		switch t.cur() {
		case '-':
			t.advance()
			t.transition(tsCommentEnd)
		case '>':
			t.advance()
			t.emitCommentPending()
			t.transition(tsData)
		case jpEOF:
			t.emitCommentPending()
			t.transition(tsData)
		default:
			t.commentPending.data.appendRune('-')
			t.transition(tsComment)
		}
	case tsComment:
		switch t.cur() {
		case '-':
			t.advanceTransition(tsCommentEndDash)
		case jpNUL:
			t.advance()
			t.commentPending.data.appendRune(jpRepl)
		case jpEOF:
			t.emitCommentPending()
			t.transition(tsData)
		default:
			t.commentPending.data.appendStr(t.consumeToAny('-', jpNUL))
		}
	case tsCommentEndDash:
		switch c := t.consume(); c {
		case '-':
			t.transition(tsCommentEnd)
		case jpNUL:
			t.commentPending.data.appendStr("-\uFFFD")
			t.transition(tsComment)
		case jpEOF:
			t.emitCommentPending()
			t.transition(tsData)
		default:
			t.commentPending.data.appendStr("-")
			t.commentPending.data.appendRune(c)
			t.transition(tsComment)
		}
	case tsCommentEnd:
		switch c := t.consume(); c {
		case '>':
			t.emitCommentPending()
			t.transition(tsData)
		case jpNUL:
			t.commentPending.data.appendStr("--\uFFFD")
			t.transition(tsComment)
		case '!':
			t.transition(tsCommentEndBang)
		case '-':
			t.commentPending.data.appendRune('-')
		case jpEOF:
			t.emitCommentPending()
			t.transition(tsData)
		default:
			t.commentPending.data.appendStr("--")
			t.commentPending.data.appendRune(c)
			t.transition(tsComment)
		}
	case tsCommentEndBang:
		switch c := t.consume(); c {
		case '-':
			t.commentPending.data.appendStr("--!")
			t.transition(tsCommentEndDash)
		case '>':
			t.emitCommentPending()
			t.transition(tsData)
		case jpNUL:
			t.commentPending.data.appendStr("--!\uFFFD")
			t.transition(tsComment)
		case jpEOF:
			t.emitCommentPending()
			t.transition(tsData)
		default:
			t.commentPending.data.appendStr("--!")
			t.commentPending.data.appendRune(c)
			t.transition(tsComment)
		}
	default:
		t.stepDoctype()
	}
}

// quotedAttrValue 对应 AttributeValue_doubleQuoted / singleQuoted。
func (t *jpTokenizer) quotedAttrValue(quote rune, self jpTS) {
	if v := t.consumeToAny(jpNUL, '&', quote); v != "" {
		t.tagPending.attrValue.appendStr(v)
	} else {
		t.tagPending.emptyAttrV = true
	}
	switch c := t.consume(); c {
	case quote:
		t.transition(tsAfterAttrValueQuoted)
	case '&':
		if ref := t.charRef(quote, true); ref != nil {
			t.appendAttrCPs(ref)
		} else {
			t.tagPending.attrValue.appendRune('&')
		}
	case jpNUL:
		t.tagPending.attrValue.appendRune(jpRepl)
	case jpEOF:
		t.transition(tsData)
	default:
		t.tagPending.attrValue.appendRune(c)
	}
	_ = self
}

func (t *jpTokenizer) appendAttrCPs(cps []int) {
	for _, cp := range cps {
		t.tagPending.attrValue.appendCP(cp)
	}
}

func (t *jpTokenizer) stepDoctype() {
	d := t.doctypePending
	quirk := func() {
		d.forceQuirks = true
		t.emitDoctypePending()
		t.transition(tsData)
	}
	switch t.state {
	case tsDoctype:
		switch c := t.cur(); c {
		case '\t', '\n', '\r', '\f', ' ':
			t.advanceTransition(tsBeforeDoctypeName)
		case '>':
			t.transition(tsBeforeDoctypeName)
		case jpEOF:
			t.createDoctypePending()
			t.doctypePending.forceQuirks = true
			t.emitDoctypePending()
			t.transition(tsData)
		default:
			t.transition(tsBeforeDoctypeName)
		}
	case tsBeforeDoctypeName:
		if t.matchesAsciiAlpha() {
			t.createDoctypePending()
			t.transition(tsDoctypeName)
			return
		}
		switch c := t.cur(); c {
		case '\t', '\n', '\r', '\f', ' ':
			t.advance()
		case jpNUL:
			t.createDoctypePending()
			t.doctypePending.dtName.appendRune(jpRepl)
			t.advanceTransition(tsDoctypeName)
		case '>':
			t.createDoctypePending()
			t.doctypePending.forceQuirks = true
			t.advance()
			t.emitDoctypePending()
			t.transition(tsData)
		case jpEOF:
			t.createDoctypePending()
			t.doctypePending.forceQuirks = true
			t.emitDoctypePending()
			t.transition(tsData)
		default:
			t.createDoctypePending()
			t.doctypePending.dtName.appendRune(c)
			t.advanceTransition(tsDoctypeName)
		}
	case tsDoctypeName:
		if t.matchesAsciiAlpha() {
			d.dtName.appendStr(t.consumeLetterSequence())
			return
		}
		switch c := t.consume(); c {
		case '>':
			t.emitDoctypePending()
			t.transition(tsData)
		case '\t', '\n', '\r', '\f', ' ':
			t.transition(tsAfterDoctypeName)
		case jpNUL:
			d.dtName.appendRune(jpRepl)
		case jpEOF:
			quirk()
		default:
			d.dtName.appendRune(c)
		}
	case tsAfterDoctypeName:
		switch {
		case t.isEmpty():
			quirk()
		case t.matchesAny('\t', '\n', '\r', '\f', ' '):
			t.advance()
		case t.matches('>'):
			t.emitDoctypePending()
			t.advanceTransition(tsData)
		case t.matchConsumeIgnoreCase("PUBLIC"):
			d.pubSys = "PUBLIC"
			t.transition(tsAfterDoctypePublicKeyword)
		case t.matchConsumeIgnoreCase("SYSTEM"):
			d.pubSys = "SYSTEM"
			t.transition(tsAfterDoctypeSystemKeyword)
		default:
			d.forceQuirks = true
			t.transition(tsBogusDoctype)
		}
	case tsAfterDoctypePublicKeyword:
		switch c := t.consume(); c {
		case '\t', '\n', '\r', '\f', ' ':
			t.transition(tsBeforeDoctypePublicID)
		case '"':
			t.transition(tsDoctypePublicIDDouble)
		case '\'':
			t.transition(tsDoctypePublicIDSingle)
		case '>', jpEOF:
			quirk()
		default:
			t.unconsume()
			d.forceQuirks = true
			t.transition(tsBogusDoctype)
		}
	case tsBeforeDoctypePublicID:
		switch c := t.consume(); c {
		case '\t', '\n', '\r', '\f', ' ':
		case '"':
			t.transition(tsDoctypePublicIDDouble)
		case '\'':
			t.transition(tsDoctypePublicIDSingle)
		case '>', jpEOF:
			quirk()
		default:
			t.unconsume()
			d.forceQuirks = true
			t.transition(tsBogusDoctype)
		}
	case tsDoctypePublicIDDouble:
		t.doctypeID(&d.pubID, '"', tsAfterDoctypePublicID)
	case tsDoctypePublicIDSingle:
		t.doctypeID(&d.pubID, '\'', tsAfterDoctypePublicID)
	case tsAfterDoctypePublicID:
		switch c := t.consume(); c {
		case '\t', '\n', '\r', '\f', ' ':
			t.transition(tsBetweenPubAndSys)
		case '>':
			t.emitDoctypePending()
			t.transition(tsData)
		case '"':
			t.transition(tsDoctypeSystemIDDouble)
		case '\'':
			t.transition(tsDoctypeSystemIDSingle)
		case jpEOF:
			quirk()
		default:
			t.unconsume()
			d.forceQuirks = true
			t.transition(tsBogusDoctype)
		}
	case tsBetweenPubAndSys:
		switch c := t.consume(); c {
		case '\t', '\n', '\r', '\f', ' ':
		case '>':
			t.emitDoctypePending()
			t.transition(tsData)
		case '"':
			t.transition(tsDoctypeSystemIDDouble)
		case '\'':
			t.transition(tsDoctypeSystemIDSingle)
		case jpEOF:
			quirk()
		default: // 含 '['
			t.unconsume()
			d.forceQuirks = true
			t.transition(tsBogusDoctype)
		}
	case tsAfterDoctypeSystemKeyword:
		switch c := t.consume(); c {
		case '\t', '\n', '\r', '\f', ' ':
			t.transition(tsBeforeDoctypeSystemID)
		case '>', jpEOF:
			quirk()
		case '"':
			t.transition(tsDoctypeSystemIDDouble)
		case '\'':
			t.transition(tsDoctypeSystemIDSingle)
		default:
			t.unconsume()
			d.forceQuirks = true
			t.transition(tsBogusDoctype)
		}
	case tsBeforeDoctypeSystemID:
		switch c := t.consume(); c {
		case '\t', '\n', '\r', '\f', ' ':
		case '"':
			t.transition(tsDoctypeSystemIDDouble)
		case '\'':
			t.transition(tsDoctypeSystemIDSingle)
		case '>', jpEOF:
			quirk()
		default:
			t.unconsume()
			d.forceQuirks = true
			t.transition(tsBogusDoctype)
		}
	case tsDoctypeSystemIDDouble:
		t.doctypeID(&d.sysID, '"', tsAfterDoctypeSystemID)
	case tsDoctypeSystemIDSingle:
		t.doctypeID(&d.sysID, '\'', tsAfterDoctypeSystemID)
	case tsAfterDoctypeSystemID:
		switch c := t.consume(); c {
		case '\t', '\n', '\r', '\f', ' ':
		case '>':
			t.emitDoctypePending()
			t.transition(tsData)
		case jpEOF:
			quirk()
		default: // 含 '['：不强制怪异模式
			t.unconsume()
			t.transition(tsBogusDoctype)
		}
	case tsBogusDoctype:
		switch t.cur() {
		case '>':
			t.advance()
			t.emitDoctypePending()
			t.transition(tsData)
		case jpEOF:
			t.emitDoctypePending()
			t.transition(tsData)
		default:
			t.advance()
		}
	case tsCdataSection:
		t.dataBuffer.appendStr(t.consumeToAny(']', jpNUL))
		if t.cur() == jpNUL {
			t.dataBuffer.appendRune(t.consume())
			return
		}
		if t.matchConsume("]]>") || t.isEmpty() {
			tok := &jpToken{typ: jtChar, isCData: true}
			s := t.dataBuffer.val()
			tok.data.set(s)
			tok.hasNull = strings.IndexByte(s, 0) >= 0
			t.emitToken(tok)
			t.transition(tsData)
		} else if t.matches(']') {
			t.dataBuffer.appendRune(t.consume())
		}
	}
}

// doctypeID 对应 DoctypePublicIdentifier_*、DoctypeSystemIdentifier_* 四个引号状态。
func (t *jpTokenizer) doctypeID(id *jpBuf, quote rune, after jpTS) {
	switch c := t.consume(); c {
	case quote:
		t.transition(after)
	case jpNUL:
		id.appendRune(jpRepl)
	case '>', jpEOF:
		t.doctypePending.forceQuirks = true
		t.emitDoctypePending()
		t.transition(tsData)
	default:
		id.appendRune(c)
	}
}

// ========== HtmlTreeBuilder ==========

type jpState uint8

const (
	stInitial jpState = iota
	stBeforeHtml
	stBeforeHead
	stInHead
	stAfterHead
	stInBody
	stText
	stInTable
	stInTableText
	stInCaption
	stInColumnGroup
	stInTableBody
	stInRow
	stInCell
	stInTemplate
	stAfterBody
	stInFrameset
	stAfterFrameset
	stAfterAfterBody
	stAfterAfterFrameset
	stForeign
)

const (
	jpMaxFormattingElements     = 512 // 含标记
	jpMaxUsedFormattingElements = 12
	jpMaxDepth                  = 512 // Parser 默认最大嵌套深度
)

type jpNoscript struct {
	boundary  *jpNode
	savedForm *jpNode
}

type jpBuilder struct {
	tk  *jpTokenizer
	doc *jpNode

	stack      []*jpNode
	state      jpState
	origState  jpState
	headEl     *jpNode
	formEl     *jpNode
	contextEl  *jpNode
	fragRoot   *jpNode
	formatting []*jpNode // nil 为作用域标记
	tmplModes  []jpState
	noscript   *jpNoscript
	pending    []*jpToken // 表格里暂存的字符令牌

	framesetOk      bool
	fosterInserts   bool
	fragmentParsing bool

	seen map[string]bool // 见过自闭合写法的外来标签（Jsoup 的 Tag 在一次解析内共享）
}

func newJpBuilder(input string) *jpBuilder {
	tb := &jpBuilder{
		doc:        &jpNode{kind: jpDocument},
		state:      stInitial,
		framesetOk: true,
		seen:       map[string]bool{},
	}
	tb.tk = newJpTokenizer(input, tb)
	return tb
}

// jpParseDocument 对应 Jsoup.parse(html)：返回 Document 与「见过自闭合」的外来标签集合。
func jpParseDocument(input string) (*jpNode, map[string]bool) {
	tb := newJpBuilder(input)
	tb.run()
	return tb.doc, tb.seen
}

// jpParseBodyFragment 对应 Jsoup.parseBodyFragment(html)：以 body 为上下文解析，返回装着结果的 body 副本。
func jpParseBodyFragment(input string) (*jpNode, map[string]bool) {
	tb := newJpBuilder(input)
	tb.fragmentParsing = true
	tb.contextEl = &jpNode{kind: jpElement, name: "body", norm: "body", ns: jpNsHTML}
	tb.fragRoot = &jpNode{kind: jpElement, name: "html", norm: "html", ns: jpNsHTML}
	tb.doc.appendChild(tb.contextEl)
	tb.push(tb.fragRoot)
	tb.resetInsertionMode()
	tb.run()
	return tb.contextEl, tb.seen
}

func (tb *jpBuilder) run() {
	for {
		tok := tb.readToken()
		tb.process(tok)
		if tok == tb.tk.charPending {
			tok.resetChar()
		}
		if tok.typ == jtEOF {
			return
		}
	}
}

// readToken 对应 HtmlTreeBuilder#readToken：在逐字符处理空白的插入模式里，先把前导空白单独读出来。
func (tb *jpBuilder) readToken() *jpToken {
	if tb.noscript == nil && tb.useCurrentOrForeignInsert(tb.tk.charPending) {
		switch tb.state {
		case stInitial, stBeforeHtml, stBeforeHead, stInHead, stAfterHead, stInColumnGroup, stAfterBody,
			stAfterAfterBody, stAfterAfterFrameset:
			return tb.tk.readWhitespace()
		}
	}
	return tb.tk.read()
}

func (tb *jpBuilder) process(t *jpToken) bool {
	if tb.noscript != nil && tb.state != stText {
		return tb.processNoscriptToken(t)
	}
	if tb.useCurrentOrForeignInsert(t) {
		return tb.processState(tb.state, t)
	}
	return tb.processState(stForeign, t)
}

func (tb *jpBuilder) processIn(t *jpToken, st jpState) bool { return tb.processState(st, t) }

func (tb *jpBuilder) transition(s jpState) { tb.state = s }
func (tb *jpBuilder) markInsertionMode()   { tb.origState = tb.state }

func (tb *jpBuilder) processStartTag(name string) bool { return tb.process(jpStartToken(name)) }
func (tb *jpBuilder) processEndTag(name string) bool   { return tb.process(jpEndToken(name)) }

// ----- 栈 -----

func (tb *jpBuilder) hasCurrentElement() bool { return len(tb.stack) > 0 }
func (tb *jpBuilder) currentElement() *jpNode { return tb.stack[len(tb.stack)-1] }

func (tb *jpBuilder) currentElOrDoc() *jpNode {
	if len(tb.stack) > 0 {
		return tb.currentElement()
	}
	return tb.doc
}

func (tb *jpBuilder) push(el *jpNode) { tb.stack = append(tb.stack, el) }

func (tb *jpBuilder) pop() *jpNode {
	n := tb.stack[len(tb.stack)-1]
	tb.stack = tb.stack[:len(tb.stack)-1]
	return n
}

func (tb *jpBuilder) currentElementIs(name string) bool {
	return tb.currentElementIsNS(name, jpNsHTML)
}

func (tb *jpBuilder) currentElementIsNS(name, ns string) bool {
	if !tb.hasCurrentElement() {
		return false
	}
	c := tb.currentElement()
	return c.norm == name && c.ns == ns
}

func (tb *jpBuilder) adjustedCurrentElement() *jpNode {
	if tb.fragmentParsing && len(tb.stack) == 1 && tb.contextEl != nil {
		return tb.contextEl
	}
	return tb.currentElement()
}

func (tb *jpBuilder) currentElNs() string { return tb.adjustedCurrentElement().ns }

func (tb *jpBuilder) getFromStack(name string) *jpNode {
	for i := len(tb.stack) - 1; i >= 0; i-- {
		if tb.stack[i].isHTMLNamed(name) {
			return tb.stack[i]
		}
	}
	return nil
}

func (tb *jpBuilder) onStack(name string) bool { return tb.getFromStack(name) != nil }

func (tb *jpBuilder) onStackEl(el *jpNode) bool {
	for _, n := range tb.stack {
		if n == el {
			return true
		}
	}
	return false
}

func (tb *jpBuilder) removeFromStack(el *jpNode) bool {
	for i := len(tb.stack) - 1; i >= 0; i-- {
		if tb.stack[i] == el {
			tb.stack = append(tb.stack[:i], tb.stack[i+1:]...)
			return true
		}
	}
	return false
}

func (tb *jpBuilder) popStackToClose(name string) *jpNode {
	for i := len(tb.stack) - 1; i >= 0; i-- {
		el := tb.pop()
		if el.isHTMLNamed(name) {
			return el
		}
	}
	return nil
}

func (tb *jpBuilder) popStackToCloseAnyNamespace(name string) {
	for i := len(tb.stack) - 1; i >= 0; i-- {
		if tb.pop().norm == name {
			return
		}
	}
}

var jpHeadings = jpSet("h1", "h2", "h3", "h4", "h5", "h6")

func (tb *jpBuilder) popStackToCloseSet(names map[string]bool) {
	for i := len(tb.stack) - 1; i >= 0; i-- {
		el := tb.pop()
		if el.isHTML() && names[el.norm] {
			break
		}
	}
}

func (tb *jpBuilder) clearStackToContext(names ...string) {
	for i := len(tb.stack) - 1; i >= 0; i-- {
		next := tb.stack[i]
		if next.isHTML() {
			stop := next.norm == "html"
			for _, n := range names {
				if next.norm == n {
					stop = true
				}
			}
			if stop {
				break
			}
		}
		tb.pop()
	}
}

func (tb *jpBuilder) clearStackToTableContext() { tb.clearStackToContext("table", "template") }
func (tb *jpBuilder) clearStackToTableBodyContext() {
	tb.clearStackToContext("tbody", "tfoot", "thead", "template")
}
func (tb *jpBuilder) clearStackToTableRowContext() { tb.clearStackToContext("tr", "template") }

func (tb *jpBuilder) insertOnStackAfter(after, in *jpNode) {
	i := -1
	for j := len(tb.stack) - 1; j >= 0; j-- {
		if tb.stack[j] == after {
			i = j
			break
		}
	}
	if i == -1 {
		tb.stack = append(tb.stack, in)
		return
	}
	tb.stack = append(tb.stack, nil)
	copy(tb.stack[i+2:], tb.stack[i+1:])
	tb.stack[i+1] = in
}

// ----- 作用域 -----

func (tb *jpBuilder) inSpecificScope(target string, boundary int) bool {
	for i := len(tb.stack) - 1; i >= 0; i-- {
		el := tb.stack[i]
		if el.isHTMLNamed(target) {
			return true
		}
		if el.opts()&boundary != 0 {
			return false
		}
	}
	return false
}

func (tb *jpBuilder) hasHeadingInScope() bool {
	for i := len(tb.stack) - 1; i >= 0; i-- {
		el := tb.stack[i]
		if el.isHTML() && jpHeadings[el.norm] {
			return true
		}
		if el.opts()&jpOptScope != 0 {
			return false
		}
	}
	return false
}

func (tb *jpBuilder) inScope(name string) bool { return tb.inSpecificScope(name, jpOptScope) }

func (tb *jpBuilder) inScopeEl(target *jpNode) bool {
	for i := len(tb.stack) - 1; i >= 0; i-- {
		el := tb.stack[i]
		if el == target {
			return true
		}
		if el.opts()&jpOptScope != 0 {
			return false
		}
	}
	return false
}

func (tb *jpBuilder) inListItemScope(name string) bool {
	return tb.inSpecificScope(name, jpOptScope|jpOptListScope)
}
func (tb *jpBuilder) inButtonScope(name string) bool {
	return tb.inSpecificScope(name, jpOptScope|jpOptButtonScope)
}
func (tb *jpBuilder) inTableScope(name string) bool { return tb.inSpecificScope(name, jpOptTableScope) }

// ----- 隐含结束标签 -----

func (tb *jpBuilder) generateImpliedEndTagsExcept(exclude string) {
	for tb.hasCurrentElement() && tb.currentElement().opts()&jpOptImpliedEnd != 0 {
		if exclude != "" && tb.currentElementIs(exclude) {
			break
		}
		tb.pop()
	}
}

func (tb *jpBuilder) generateImpliedEndTags() { tb.generateImpliedEndTagsThorough(false) }

func (tb *jpBuilder) generateImpliedEndTagsThorough(thorough bool) {
	opt := jpOptImpliedEnd
	if thorough {
		opt = jpOptThorough
	}
	for tb.hasCurrentElement() && tb.currentElement().opts()&opt != 0 {
		tb.pop()
	}
}

func (tb *jpBuilder) closeElement(name string) {
	tb.generateImpliedEndTagsExcept(name)
	tb.popStackToClose(name)
}

func (tb *jpBuilder) isSpecial(el *jpNode) bool { return el.opts()&jpOptSpecial != 0 }

// ----- 元素与节点的创建、插入 -----

// jpSvgTags、jpSvgAttrs 对应 ForeignNames：SVG 标签与属性的大小写还原。
var jpSvgTags = []string{"altGlyph", "altGlyphDef", "altGlyphItem", "animateColor", "animateMotion",
	"animateTransform", "clipPath", "feBlend", "feColorMatrix", "feComponentTransfer",
	"feComposite", "feConvolveMatrix", "feDiffuseLighting", "feDisplacementMap", "feDistantLight",
	"feDropShadow", "feFlood", "feFuncA", "feFuncB", "feFuncG", "feFuncR",
	"feGaussianBlur", "feImage", "feMerge", "feMergeNode", "feMorphology",
	"feOffset", "fePointLight", "feSpecularLighting", "feSpotLight", "feTile",
	"feTurbulence", "foreignObject", "glyphRef", "linearGradient", "radialGradient", "textPath"}

var jpSvgAttrs = []string{"attributeName", "attributeType", "baseFrequency", "baseProfile", "calcMode",
	"clipPathUnits", "diffuseConstant", "edgeMode", "filterUnits", "glyphRef",
	"gradientTransform", "gradientUnits", "kernelMatrix", "kernelUnitLength", "keyPoints",
	"keySplines", "keyTimes", "lengthAdjust", "limitingConeAngle", "markerHeight",
	"markerUnits", "markerWidth", "maskContentUnits", "maskUnits", "numOctaves",
	"pathLength", "patternContentUnits", "patternTransform", "patternUnits", "pointsAtX",
	"pointsAtY", "pointsAtZ", "preserveAlpha", "preserveAspectRatio", "primitiveUnits",
	"refX", "refY", "repeatCount", "repeatDur", "requiredExtensions",
	"requiredFeatures", "specularConstant", "specularExponent", "spreadMethod", "startOffset",
	"stdDeviation", "stitchTiles", "surfaceScale", "systemLanguage", "tableValues",
	"targetX", "targetY", "textLength", "viewBox", "viewTarget",
	"xChannelSelector", "yChannelSelector", "zoomAndPan"}

func jpForeignTagName(name, ns string) string {
	if ns == jpNsSVG {
		for _, s := range jpSvgTags {
			if jpEqualFold(s, name) {
				return s
			}
		}
	}
	return jpLower(name)
}

// createElementFor 对应 HtmlTreeBuilder#createElementFor：规范化属性名并按首个胜出去重。
func (tb *jpBuilder) createElementFor(start *jpToken, ns string) *jpNode {
	el := &jpNode{kind: jpElement, ns: ns}
	if ns == jpNsHTML {
		el.name, el.norm = start.norm, start.norm
	} else {
		el.name, el.norm = start.name.val(), start.norm
	}
	if len(start.attrs) > 0 {
		attrs := make([]jpAttr, len(start.attrs))
		copy(attrs, start.attrs)
		for i := range attrs {
			if ns == jpNsHTML {
				attrs[i].key = jpLower(attrs[i].key)
			} else {
				attrs[i].key = jpForeignAttrName(attrs[i].key, ns)
			}
		}
		out := attrs[:0]
		for _, a := range attrs {
			dup := false
			for _, b := range out {
				if jpEqualFold(a.key, b.key) {
					dup = true
					break
				}
			}
			if !dup {
				out = append(out, a)
			}
		}
		el.attrs = out
	}
	return el
}

func jpForeignAttrName(key, ns string) string {
	if ns == jpNsSVG {
		for _, s := range jpSvgAttrs {
			if jpEqualFold(s, key) {
				return s
			}
		}
	} else if ns == jpNsMath && jpEqualFold(key, "definitionURL") {
		return "definitionURL"
	}
	return jpLower(key)
}

func (tb *jpBuilder) doInsertElement(el *jpNode) {
	// enforceStackDepthLimit：达到最大深度时先弹出最深的元素
	for len(tb.stack) >= jpMaxDepth {
		trimmed := tb.pop()
		tb.onStackPrunedForDepth(trimmed)
	}
	tb.insertNode(el, tb.currentElOrDoc())
	tb.push(el)
}

func (tb *jpBuilder) onStackPrunedForDepth(el *jpNode) {
	if el == tb.headEl {
		tb.headEl = nil
	}
	if el == tb.formEl {
		tb.formEl = nil
	}
	tb.removeFromActiveFormattingElements(el)
	if el.norm == "template" {
		tb.clearFormattingElementsToLastMarker()
		if len(tb.tmplModes) > 0 {
			tb.popTemplateMode()
		}
		tb.resetInsertionMode()
	} else if tb.noscript != nil && el == tb.noscript.boundary {
		tb.restoreNoscriptState()
	}
}

func (tb *jpBuilder) markSeenSelfClose(el *jpNode) {
	if el.ns != jpNsHTML {
		tb.seen[el.ns+":"+el.name] = true
	}
}

func (tb *jpBuilder) insertElementFor(start *jpToken) *jpNode {
	el := tb.createElementFor(start, jpNsHTML)
	tb.doInsertElement(el)
	if start.selfClosing {
		tb.markSeenSelfClose(el)
	}
	if jpVoidTags[el.norm] {
		tb.pop()
	}
	return el
}

func (tb *jpBuilder) insertForeignElementFor(start *jpToken, ns string) *jpNode {
	start.setName(jpForeignTagName(start.name.val(), ns))
	el := tb.createElementFor(start, ns)
	tb.doInsertElement(el)
	if start.selfClosing {
		tb.markSeenSelfClose(el)
		tb.pop()
	}
	return el
}

func (tb *jpBuilder) insertEmptyElementFor(start *jpToken) *jpNode {
	el := tb.createElementFor(start, jpNsHTML)
	tb.doInsertElement(el)
	tb.pop()
	return el
}

func (tb *jpBuilder) insertFormElement(start *jpToken, onStack bool) *jpNode {
	el := tb.createElementFor(start, jpNsHTML)
	if !tb.isParsingTemplateContents() {
		tb.formEl = el
	}
	tb.doInsertElement(el)
	if !onStack {
		tb.pop()
	}
	return el
}

// insertionTarget：解析器内部的 html 根只用于树构建，片段内容属于 context 副本。
func (tb *jpBuilder) insertionTarget(target *jpNode) *jpNode {
	if target == tb.fragRoot && tb.contextEl != nil {
		return tb.contextEl
	}
	return target
}

func (tb *jpBuilder) insertNode(n, target *jpNode) {
	if tb.fosterInserts && target.isHTML() && jpTableFoster[target.norm] {
		tb.insertInFosterParent(n)
	} else {
		tb.insertionTarget(target).appendChild(n)
	}
}

func (tb *jpBuilder) insertInFosterParent(n *jpNode) {
	for pos := len(tb.stack) - 1; pos >= 0; pos-- {
		el := tb.stack[pos]
		if el.isHTMLNamed("template") {
			el.appendChild(n)
			return
		}
		if el.isHTMLNamed("table") {
			if el.parent != nil {
				el.before(n)
			} else {
				tb.insertionTarget(tb.stack[pos-1]).appendChild(n)
			}
			return
		}
	}
	tb.insertionTarget(tb.stack[0]).appendChild(n)
}

// insertAdopted 把节点移到 adoption agency 的插入位置。
func (tb *jpBuilder) insertAdopted(n, target *jpNode) {
	if tb.fosterInserts && target.isHTML() && jpTableFoster[target.norm] {
		for pos := len(tb.stack) - 1; pos >= 0; pos-- {
			el := tb.stack[pos]
			if el.isHTMLNamed("template") {
				jpInsertAdopted(n, el, nil)
				return
			}
			if el.isHTMLNamed("table") {
				if el.parent != nil {
					jpInsertAdopted(n, el.parent, el)
				} else {
					jpInsertAdopted(n, tb.insertionTarget(tb.stack[pos-1]), nil)
				}
				return
			}
		}
		target = tb.stack[0]
	}
	jpInsertAdopted(n, tb.insertionTarget(target), nil)
}

func jpInsertAdopted(n, parent, before *jpNode) {
	if n.parent != nil {
		n.detach()
	}
	if n.parent != nil || (before != nil && before.parent != parent) {
		return
	}
	if parent.kind == jpDocument && jpChildElementCount(parent) != 0 {
		return
	}
	for a := parent; a != nil; a = a.parent {
		if a == n {
			return
		}
	}
	if before == nil {
		parent.appendChild(n)
	} else {
		before.before(n)
	}
}

func jpChildElementCount(n *jpNode) int {
	c := 0
	for _, ch := range n.children {
		if ch.kind == jpElement {
			c++
		}
	}
	return c
}

func (tb *jpBuilder) insertCommentNode(t *jpToken) { tb.insertCommentNodeTo(t, tb.currentElOrDoc()) }

func (tb *jpBuilder) insertCommentNodeTo(t *jpToken, target *jpNode) {
	var n *jpNode
	if t.isPI {
		n = &jpNode{kind: jpPI, target: t.target.val(), data: t.data.val()}
	} else {
		n = &jpNode{kind: jpComment, data: t.data.val()}
	}
	tb.insertionTarget(target).appendChild(n)
}

func (tb *jpBuilder) insertCharacterNode(t *jpToken) { tb.insertCharacterNodeR(t, false) }

func (tb *jpBuilder) insertCharacterNodeR(t *jpToken, replace bool) {
	t.normalizeNulls(replace)
	if t.data.isEmpty() {
		return
	}
	target := tb.currentElOrDoc()
	n := tb.createCharacterNode(t, tb.insertionTarget(target))
	tb.insertNode(n, target)
}

func (tb *jpBuilder) insertCharacterToElement(t *jpToken, el *jpNode) {
	target := tb.insertionTarget(el)
	n := tb.createCharacterNode(t, target)
	target.appendChild(n)
}

func (tb *jpBuilder) createCharacterNode(t *jpToken, target *jpNode) *jpNode {
	data := t.data.val()
	switch {
	case t.isCData:
		return &jpNode{kind: jpCData, data: data}
	case target.isDataTag():
		return &jpNode{kind: jpData, data: data}
	}
	return &jpNode{kind: jpText, data: data}
}

// ----- 前景/外来内容分派 -----

func jpIsMathmlTextIntegration(el *jpNode) bool {
	return el.ns == jpNsMath && (el.norm == "mi" || el.norm == "mn" || el.norm == "mo" || el.norm == "ms" || el.norm == "mtext")
}

func jpIsHTMLIntegration(el *jpNode) bool {
	if el.ns == jpNsMath && el.norm == "annotation-xml" {
		enc := jpLower(el.attrOf("encoding"))
		if enc == "text/html" || enc == "application/xhtml+xml" {
			return true
		}
	}
	return el.ns == jpNsSVG && (el.name == "desc" || el.name == "foreignObject" || el.name == "title")
}

func (tb *jpBuilder) useCurrentOrForeignInsert(t *jpToken) bool {
	if len(tb.stack) == 0 {
		return true
	}
	el := tb.adjustedCurrentElement()
	if el.ns == jpNsHTML {
		return true
	}
	if jpIsMathmlTextIntegration(el) {
		if t.isStartTag() && t.norm != "mglyph" && t.norm != "malignmark" {
			return true
		}
		if t.isCharacter() {
			return true
		}
	}
	if el.ns == jpNsMath && el.norm == "annotation-xml" && t.isStartTag() && t.norm == "svg" {
		return true
	}
	if jpIsHTMLIntegration(el) && (t.isStartTag() || t.isCharacter()) {
		return true
	}
	return t.isEOF()
}

// ----- 重置插入模式 -----

func (tb *jpBuilder) resetInsertionMode() bool {
	orig := tb.state
	if len(tb.stack) == 0 {
		tb.transition(stInBody)
	}
	for pos := len(tb.stack) - 1; pos >= 0; pos-- {
		last := pos == 0
		node := tb.stack[pos]
		if last && tb.fragmentParsing {
			node = tb.contextEl
		}
		name := ""
		if node != nil && node.isHTML() {
			name = node.norm
		}
		switch name {
		case "td", "th":
			if !last {
				tb.transition(stInCell)
				return tb.state != orig
			}
		case "tr":
			tb.transition(stInRow)
			return tb.state != orig
		case "tbody", "thead", "tfoot":
			tb.transition(stInTableBody)
			return tb.state != orig
		case "caption":
			tb.transition(stInCaption)
			return tb.state != orig
		case "colgroup":
			tb.transition(stInColumnGroup)
			return tb.state != orig
		case "table":
			tb.transition(stInTable)
			return tb.state != orig
		case "template":
			tb.transition(tb.currentTemplateMode())
			return tb.state != orig
		case "head":
			if !last {
				tb.transition(stInHead)
				return tb.state != orig
			}
		case "body":
			tb.transition(stInBody)
			return tb.state != orig
		case "frameset":
			tb.transition(stInFrameset)
			return tb.state != orig
		case "html":
			if tb.headEl == nil {
				tb.transition(stBeforeHead)
			} else {
				tb.transition(stAfterHead)
			}
			return tb.state != orig
		}
		if last {
			tb.transition(stInBody)
			break
		}
	}
	return tb.state != orig
}

// resetBody 对应 HtmlTreeBuilder#resetBody：AfterBody 之后又来内容时，把 body 放回栈并回到 InBody。
func (tb *jpBuilder) resetBody() {
	if !tb.onStack("body") {
		if b := jpFindBody(tb.doc); b != nil {
			tb.push(b)
		}
	}
	tb.transition(stInBody)
}

func jpFindBody(n *jpNode) *jpNode {
	for _, c := range n.children {
		if c.kind != jpElement {
			continue
		}
		if c.norm == "body" {
			return c
		}
		if r := jpFindBody(c); r != nil {
			return r
		}
	}
	return nil
}

func (tb *jpBuilder) isFragmentParsing() bool { return tb.fragmentParsing }

func (tb *jpBuilder) fragmentContextIs(name string) bool {
	return tb.fragmentParsing && tb.contextEl != nil && tb.contextEl.isHTMLNamed(name)
}

func (tb *jpBuilder) isParsingTemplateContents() bool {
	return tb.onStack("template") || tb.fragmentContextIs("template")
}

// ----- 活动格式化元素 -----

func (tb *jpBuilder) lastFormattingElement() *jpNode {
	if n := len(tb.formatting); n > 0 {
		return tb.formatting[n-1]
	}
	return nil
}

func (tb *jpBuilder) removeLastFormattingElement() *jpNode {
	n := len(tb.formatting)
	if n == 0 {
		return nil
	}
	el := tb.formatting[n-1]
	tb.formatting = tb.formatting[:n-1]
	return el
}

func (tb *jpBuilder) addFormattingElement(pos int, el *jpNode) {
	tb.formatting = append(tb.formatting, nil)
	copy(tb.formatting[pos+1:], tb.formatting[pos:])
	tb.formatting[pos] = el
	if len(tb.formatting) > jpMaxFormattingElements {
		tb.formatting = tb.formatting[1:]
	}
}

func (tb *jpBuilder) pushActiveFormattingElements(in *jpNode) {
	tb.checkActiveFormattingElements(in)
	tb.addFormattingElement(len(tb.formatting), in)
}

func (tb *jpBuilder) insertMarkerToFormattingElements() {
	tb.addFormattingElement(len(tb.formatting), nil)
}

func (tb *jpBuilder) indexInFormatting(el *jpNode) int {
	for i, n := range tb.formatting {
		if n == el {
			return i
		}
	}
	return -1
}

func (tb *jpBuilder) replaceFormattingElement(out, in, bookmark *jpNode) {
	pos := tb.indexInFormatting(bookmark)
	switch {
	case pos == -1:
		tb.removeFromActiveFormattingElements(out)
		tb.addFormattingElement(len(tb.formatting), in)
	case bookmark == out:
		tb.formatting[pos] = in
	default:
		tb.removeFromActiveFormattingElements(out)
		tb.addFormattingElement(tb.indexInFormatting(bookmark)+1, in)
	}
}

func jpSameAttrs(a, b []jpAttr) bool {
	if len(a) != len(b) {
		return false
	}
	for _, x := range a {
		here, there := 0, 0
		for _, y := range a {
			if x.key == y.key && x.hasVal == y.hasVal && x.val == y.val {
				here++
			}
		}
		for _, y := range b {
			if x.key == y.key && x.hasVal == y.hasVal && x.val == y.val {
				there++
			}
		}
		if here != there {
			return false
		}
	}
	return true
}

// checkActiveFormattingElements 对应 Noah's Ark 子句：同名同属性的格式化元素最多留三个。
func (tb *jpBuilder) checkActiveFormattingElements(in *jpNode) {
	numSeen := 0
	size := len(tb.formatting) - 1
	ceil := size - jpMaxUsedFormattingElements
	if ceil < 0 {
		ceil = 0
	}
	for pos := size; pos >= ceil; pos-- {
		el := tb.formatting[pos]
		if el == nil {
			break
		}
		if in.norm == el.norm && jpSameAttrs(in.attrs, el.attrs) {
			numSeen++
		}
		if numSeen == 3 {
			tb.formatting = append(tb.formatting[:pos], tb.formatting[pos+1:]...)
			break
		}
	}
}

func (tb *jpBuilder) recreateElement(src *jpNode) *jpNode {
	el := &jpNode{kind: jpElement, name: src.name, norm: src.norm, ns: src.ns}
	el.attrs = append([]jpAttr(nil), src.attrs...)
	return el
}

func (tb *jpBuilder) reconstructFormattingElements() {
	last := tb.lastFormattingElement()
	if last == nil || tb.onStackEl(last) {
		return
	}
	entry := last
	size := len(tb.formatting)
	ceil := size - jpMaxUsedFormattingElements
	if ceil < 0 {
		ceil = 0
	}
	pos := size - 1
	skip := false
	for {
		if pos == ceil {
			skip = true
			break
		}
		pos--
		entry = tb.formatting[pos]
		if entry == nil || tb.onStackEl(entry) {
			break
		}
	}
	for {
		if !skip {
			pos++
			entry = tb.formatting[pos]
		}
		skip = false
		newEl := tb.recreateElement(entry)
		tb.doInsertElement(newEl)
		tb.formatting[pos] = newEl
		if pos == size-1 {
			break
		}
	}
}

func (tb *jpBuilder) clearFormattingElementsToLastMarker() {
	for len(tb.formatting) > 0 {
		if tb.removeLastFormattingElement() == nil {
			break
		}
	}
}

func (tb *jpBuilder) removeFromActiveFormattingElements(el *jpNode) {
	for pos := len(tb.formatting) - 1; pos >= 0; pos-- {
		if tb.formatting[pos] == el {
			tb.formatting = append(tb.formatting[:pos], tb.formatting[pos+1:]...)
			break
		}
	}
}

func (tb *jpBuilder) isInActiveFormattingElements(el *jpNode) bool {
	return tb.indexInFormatting(el) >= 0
}

func (tb *jpBuilder) getActiveFormattingElement(name string) *jpNode {
	for pos := len(tb.formatting) - 1; pos >= 0; pos-- {
		next := tb.formatting[pos]
		if next == nil {
			break
		}
		if next.norm == name {
			return next
		}
	}
	return nil
}

func (tb *jpBuilder) replaceActiveFormattingElement(out, in *jpNode) {
	for i := len(tb.formatting) - 1; i >= 0; i-- {
		if tb.formatting[i] == out {
			tb.formatting[i] = in
			return
		}
	}
}

// ----- 模板插入模式 -----

func (tb *jpBuilder) pushTemplateMode(s jpState) { tb.tmplModes = append(tb.tmplModes, s) }

func (tb *jpBuilder) popTemplateMode() {
	if n := len(tb.tmplModes); n > 0 {
		tb.tmplModes = tb.tmplModes[:n-1]
	}
}

func (tb *jpBuilder) currentTemplateMode() jpState {
	return tb.tmplModes[len(tb.tmplModes)-1]
}

// ----- noscript：作为普通标记解析的「岛」 -----

func (tb *jpBuilder) startNoscript(start *jpToken) {
	boundary := tb.insertElementFor(start)
	tb.enterNoscript(boundary)
}

func (tb *jpBuilder) enterNoscript(boundary *jpNode) {
	tb.noscript = &jpNoscript{boundary: boundary, savedForm: tb.formEl}
	tb.formEl = nil
}

func (tb *jpBuilder) restoreNoscriptState() {
	tb.formEl = tb.noscript.savedForm
	tb.noscript = nil
}

func (tb *jpBuilder) inNoscriptScope(name string) bool {
	if tb.noscript == nil {
		return false
	}
	for pos := len(tb.stack) - 1; pos >= 0; pos-- {
		el := tb.stack[pos]
		if el == tb.noscript.boundary {
			return false
		}
		if el.norm == name {
			return true
		}
	}
	return false
}

func (tb *jpBuilder) endNoscript() {
	boundary := -1
	for pos := len(tb.stack) - 1; pos >= 0; pos-- {
		if tb.stack[pos] == tb.noscript.boundary {
			boundary = pos
			break
		}
	}
	if boundary == -1 {
		tb.restoreNoscriptState()
		return
	}
	for len(tb.stack) > boundary {
		tb.pop()
	}
	tb.restoreNoscriptState()
}

func jpTextState(norm, ns string) (jpTS, bool) {
	if ns == jpNsHTML {
		if jpRcdataTags[norm] {
			return tsRcdata, true
		}
		if jpDataTags[norm] {
			return tsRawtext, true
		}
	} else if ns == jpNsSVG && norm == "script" {
		return tsRawtext, true
	}
	return 0, false
}

func (tb *jpBuilder) processNoscriptToken(t *jpToken) bool {
	switch t.typ {
	case jtStart:
		return tb.insertNoscriptStartTag(t)
	case jtEnd:
		return tb.closeNoscriptEndTag(t)
	case jtComment:
		tb.insertCommentNode(t)
		return true
	case jtChar:
		tb.insertCharacterNode(t)
		if !jpIsBlank(t.charData()) {
			tb.framesetOk = false
		}
		return true
	case jtDoctype:
		return false
	default: // EOF
		tb.endNoscript()
		return tb.process(t)
	}
}

func (tb *jpBuilder) insertNoscriptStartTag(start *jpToken) bool {
	textState, hasText := jpTextState(start.norm, jpNsHTML)
	el := tb.insertElementFor(start)
	if hasText {
		if start.selfClosing {
			if tb.currentElement() == el {
				tb.pop()
			}
		} else {
			tb.tk.transition(textState)
			tb.markInsertionMode()
			tb.transition(stText)
		}
	}
	tb.framesetOk = false
	return true
}

func (tb *jpBuilder) closeNoscriptEndTag(end *jpToken) bool {
	name := end.norm
	if name == "noscript" && tb.noscript.boundary != tb.fragRoot {
		tb.endNoscript()
		return true
	}
	if !tb.inNoscriptScope(name) {
		return false
	}
	tb.popStackToClose(name)
	return true
}

// processWithFosterInserts 对应 HtmlTreeBuilder#processWithFosterInserts：用 InBody 规则处理并开启 foster parenting。
func (tb *jpBuilder) processWithFosterInserts(t *jpToken) {
	prev := tb.fosterInserts
	tb.fosterInserts = true
	tb.processState(stInBody, t)
	tb.fosterInserts = prev
}

func (tb *jpBuilder) handleTextState(start *jpToken, st jpTS, has bool) {
	if has {
		tb.tk.transition(st)
	}
	tb.markInsertionMode()
	tb.transition(stText)
	tb.insertElementFor(start)
}

// mergeAttributes 对应 HtmlTreeBuilderState#mergeAttributes：html、body 重复开始标签的属性并入已有元素（用未规范化的原始属性名）。
func jpMergeAttributes(src *jpToken, dest *jpNode) {
	if !src.hasAttributes() {
		return
	}
	for _, a := range src.attrs {
		if len(dest.attrs) >= jpMaxAttributes() {
			break
		}
		if !dest.hasAttr(a.key) {
			a.hasVal = true // Attributes.put(Attribute) 以 getValue()（null 变为 ""）写入，无参数属性在这里变成 attr=""
			dest.attrs = append(dest.attrs, a)
		}
	}
}

// ========== HtmlTreeBuilderState ==========

var (
	jpBeforeHtmlToHead    = jpSet("body", "br", "head", "html")
	jpInHeadEmpty         = jpSet("base", "basefont", "bgsound", "link")
	jpInHeadEnd           = jpSet("body", "br", "html")
	jpAfterHeadBody       = jpSet("body", "br", "html")
	jpInBodyStartToHead   = jpSet("base", "basefont", "bgsound", "link", "meta", "noframes", "script", "style", "template", "title")
	jpInBodyStartPClosers = jpSet("address", "article", "aside", "blockquote", "center", "details", "dialog", "dir", "div", "dl",
		"fieldset", "figcaption", "figure", "footer", "header", "hgroup", "main", "menu", "nav", "ol", "p", "search",
		"section", "summary", "ul")
	jpLiBreakers       = jpSet("address", "div", "p")
	jpDdDt             = jpSet("dd", "dt")
	jpApplets          = jpSet("applet", "marquee", "object")
	jpMediaTags        = jpSet("param", "source", "track")
	jpInBodyStartDrop  = jpSet("caption", "col", "colgroup", "frame", "head", "tbody", "td", "tfoot", "th", "thead", "tr")
	jpInBodyEndClosers = jpSet("address", "article", "aside", "blockquote", "button", "center", "details", "dialog", "dir",
		"div", "dl", "fieldset", "figcaption", "figure", "footer", "header", "hgroup", "listing", "main", "menu", "nav",
		"ol", "pre", "search", "section", "select", "summary", "ul")
	jpAdoptionFormatters = jpSet("a", "b", "big", "code", "em", "font", "i", "nobr", "s", "small", "strike", "strong", "tt", "u")
	jpTableToBody        = jpSet("tbody", "tfoot", "thead")
	jpTableAddBody       = jpSet("td", "th", "tr")
	jpTableToHead        = jpSet("script", "style", "template")
	jpCellNames          = jpSet("td", "th")
	jpCellBody           = jpSet("body", "caption", "col", "colgroup", "html")
	jpCellTable          = jpSet("table", "tbody", "tfoot", "thead", "tr")
	jpCellCol            = jpSet("caption", "col", "colgroup", "tbody", "td", "tfoot", "th", "thead", "tr")
	jpTableEndErr        = jpSet("body", "caption", "col", "colgroup", "html", "tbody", "td", "tfoot", "th", "thead", "tr")
	jpTableFoster        = jpSet("table", "tbody", "tfoot", "thead", "tr")
	jpTableBodyExit      = jpSet("caption", "col", "colgroup", "tbody", "tfoot", "thead")
	jpTableBodyEndIgnore = jpSet("body", "caption", "col", "colgroup", "html", "td", "th", "tr")
	jpRowMissing         = jpSet("caption", "col", "colgroup", "tbody", "tfoot", "thead", "tr")
	jpRowIgnore          = jpSet("body", "caption", "col", "colgroup", "html", "td", "th")
	jpTableEndIgnore     = jpSet("tbody", "tfoot", "thead")
	jpCaptionIgnore      = jpSet("body", "col", "colgroup", "html", "tbody", "td", "tfoot", "th", "thead", "tr")
	jpTemplateToHead     = jpSet("base", "basefont", "bgsound", "link", "meta", "noframes", "script", "style", "template", "title")
	jpTemplateToTable    = jpSet("caption", "colgroup", "tbody", "tfoot", "thead")
	jpForeignToHTML      = jpSet("b", "big", "blockquote", "body", "br", "center", "code", "dd", "div", "dl", "dt", "em",
		"embed", "h1", "h2", "h3", "h4", "h5", "h6", "head", "hr", "i", "img", "li", "listing", "menu", "meta", "nobr",
		"ol", "p", "pre", "ruby", "s", "small", "span", "strike", "strong", "sub", "sup", "table", "tt", "u", "ul", "var")
)

func jpIsWhitespaceToken(t *jpToken) bool { return t.isCharacter() && jpIsBlank(t.charData()) }

func (tb *jpBuilder) processState(st jpState, t *jpToken) bool {
	switch st {
	case stInitial:
		return tb.sInitial(t)
	case stBeforeHtml:
		return tb.sBeforeHtml(t)
	case stBeforeHead:
		return tb.sBeforeHead(t)
	case stInHead:
		return tb.sInHead(t)
	case stAfterHead:
		return tb.sAfterHead(t)
	case stInBody:
		return tb.sInBody(t)
	case stText:
		return tb.sText(t)
	case stInTable:
		return tb.sInTable(t)
	case stInTableText:
		return tb.sInTableText(t)
	case stInCaption:
		return tb.sInCaption(t)
	case stInColumnGroup:
		return tb.sInColumnGroup(t)
	case stInTableBody:
		return tb.sInTableBody(t)
	case stInRow:
		return tb.sInRow(t)
	case stInCell:
		return tb.sInCell(t)
	case stInTemplate:
		return tb.sInTemplate(t)
	case stAfterBody:
		return tb.sAfterBody(t)
	case stInFrameset:
		return tb.sInFrameset(t)
	case stAfterFrameset:
		return tb.sAfterFrameset(t)
	case stAfterAfterBody:
		return tb.sAfterAfterBody(t)
	case stAfterAfterFrameset:
		return tb.sAfterAfterFrameset(t)
	default:
		return tb.sForeign(t)
	}
}

func (tb *jpBuilder) sInitial(t *jpToken) bool {
	switch {
	case jpIsWhitespaceToken(t):
		return true
	case t.isComment():
		tb.insertCommentNode(t)
	case t.isDoctype():
		name := jpLower(t.dtName.val())
		n := &jpNode{kind: jpDoctype, dtName: name, pubSys: t.pubSys, publicID: t.pubID.val(), systemID: t.sysID.val()}
		tb.doc.appendChild(n)
		if t.forceQuirks || name != "html" || jpEqualFold(n.publicID, "HTML") {
			tb.doc.quirks = true
		}
		tb.transition(stBeforeHtml)
	default:
		tb.doc.quirks = true
		tb.transition(stBeforeHtml)
		return tb.process(t)
	}
	return true
}

func (tb *jpBuilder) sBeforeHtml(t *jpToken) bool {
	anythingElse := func() bool {
		tb.processStartTag("html")
		tb.transition(stBeforeHead)
		return tb.process(t)
	}
	switch {
	case t.isDoctype():
		return false
	case t.isComment():
		tb.insertCommentNode(t)
	case jpIsWhitespaceToken(t):
		tb.insertCharacterNode(t) // 超出规范：保留空白
	case t.isStartTag() && t.norm == "html":
		tb.insertElementFor(t)
		tb.transition(stBeforeHead)
	case t.isEndTag() && jpBeforeHtmlToHead[t.norm]:
		return anythingElse()
	case t.isEndTag():
		return false
	default:
		return anythingElse()
	}
	return true
}

func (tb *jpBuilder) sBeforeHead(t *jpToken) bool {
	switch {
	case jpIsWhitespaceToken(t):
		tb.insertCharacterNode(t) // 超出规范：保留空白
	case t.isComment():
		tb.insertCommentNode(t)
	case t.isDoctype():
		return false
	case t.isStartTag() && t.norm == "html":
		return tb.processState(stInBody, t)
	case t.isStartTag() && t.norm == "head":
		head := tb.insertElementFor(t)
		tb.headEl = head
		tb.transition(stInHead)
	case t.isEndTag() && jpBeforeHtmlToHead[t.norm]:
		tb.processStartTag("head")
		return tb.process(t)
	case t.isEndTag():
		return false
	default:
		tb.processStartTag("head")
		return tb.process(t)
	}
	return true
}

func (tb *jpBuilder) sInHead(t *jpToken) bool {
	anythingElse := func() bool {
		tb.processEndTag("head")
		return tb.process(t)
	}
	if jpIsWhitespaceToken(t) {
		tb.insertCharacterNode(t) // 超出规范：保留空白
		return true
	}
	switch t.typ {
	case jtComment:
		tb.insertCommentNode(t)
	case jtDoctype:
		return false
	case jtStart:
		name := t.norm
		switch {
		case name == "html":
			return tb.processState(stInBody, t)
		case jpInHeadEmpty[name] || name == "meta":
			tb.insertEmptyElementFor(t)
		case name == "title":
			st, ok := jpTextState(name, jpNsHTML)
			tb.handleTextState(t, st, ok)
		case name == "noframes" || name == "style":
			st, ok := jpTextState(name, jpNsHTML)
			tb.handleTextState(t, st, ok)
		case name == "noscript":
			tb.startNoscript(t)
		case name == "script":
			tb.handleTextState(t, tsScriptData, true)
		case name == "head":
			return false
		case name == "template":
			tb.insertElementFor(t)
			tb.insertMarkerToFormattingElements()
			tb.framesetOk = false
			tb.transition(stInTemplate)
			tb.pushTemplateMode(stInTemplate)
		default:
			return anythingElse()
		}
	case jtEnd:
		name := t.norm
		switch {
		case name == "head":
			tb.pop()
			tb.transition(stAfterHead)
		case jpInHeadEnd[name]:
			return anythingElse()
		case name == "template":
			if tb.onStack(name) {
				tb.generateImpliedEndTagsThorough(true)
				tb.popStackToClose(name)
				tb.clearFormattingElementsToLastMarker()
				tb.popTemplateMode()
				tb.resetInsertionMode()
			}
		default:
			return false
		}
	default:
		return anythingElse()
	}
	return true
}

func (tb *jpBuilder) sAfterHead(t *jpToken) bool {
	anythingElse := func() bool {
		tb.processStartTag("body")
		tb.framesetOk = true
		return tb.process(t)
	}
	switch {
	case jpIsWhitespaceToken(t):
		tb.insertCharacterNode(t)
	case t.isComment():
		tb.insertCommentNode(t)
	case t.isDoctype():
	case t.isStartTag():
		name := t.norm
		switch {
		case name == "html":
			return tb.processState(stInBody, t)
		case name == "body":
			tb.insertElementFor(t)
			tb.framesetOk = false
			tb.transition(stInBody)
		case name == "frameset":
			tb.insertElementFor(t)
			tb.transition(stInFrameset)
		case jpInBodyStartToHead[name]:
			head := tb.headEl
			if head != nil {
				tb.push(head)
			}
			tb.processState(stInHead, t)
			if head != nil {
				tb.removeFromStack(head)
			}
		case name == "head":
			return false
		default:
			anythingElse()
		}
	case t.isEndTag():
		name := t.norm
		if jpAfterHeadBody[name] {
			anythingElse()
		} else if name == "template" {
			tb.processState(stInHead, t)
		} else {
			return false
		}
	default:
		anythingElse()
	}
	return true
}

func (tb *jpBuilder) sInBody(t *jpToken) bool {
	switch t.typ {
	case jtChar:
		t.normalizeNulls(false)
		if t.data.isEmpty() {
			break
		}
		disable := tb.framesetOk && !jpIsWhitespaceToken(t)
		tb.reconstructFormattingElements()
		tb.insertCharacterNode(t)
		if disable {
			tb.framesetOk = false
		}
	case jtComment:
		tb.insertCommentNode(t)
	case jtDoctype:
		return false
	case jtStart:
		return tb.inBodyStartTag(t)
	case jtEnd:
		return tb.inBodyEndTag(t)
	case jtEOF:
		if len(tb.tmplModes) > 0 {
			return tb.processState(stInTemplate, t)
		}
	}
	return true
}

func (tb *jpBuilder) inBodyStartTag(t *jpToken) bool {
	name := t.norm
	switch name {
	case "a":
		if tb.getActiveFormattingElement("a") != nil {
			tb.processEndTag("a")
			if remaining := tb.getFromStack("a"); remaining != nil {
				tb.removeFromActiveFormattingElements(remaining)
				tb.removeFromStack(remaining)
			}
		}
		tb.reconstructFormattingElements()
		el := tb.insertElementFor(t)
		tb.pushActiveFormattingElements(el)
	case "span":
		tb.reconstructFormattingElements()
		tb.insertElementFor(t)
	case "li":
		tb.framesetOk = false
		for i := len(tb.stack) - 1; i > 0; i-- {
			el := tb.stack[i]
			if el.norm == "li" {
				tb.processEndTag("li")
				break
			}
			if tb.isSpecial(el) && !jpLiBreakers[el.norm] {
				break
			}
		}
		if tb.inButtonScope("p") {
			tb.processEndTag("p")
		}
		tb.insertElementFor(t)
	case "html":
		if tb.onStack("template") {
			return false
		}
		if len(tb.stack) > 0 {
			jpMergeAttributes(t, tb.stack[0])
		}
	case "body":
		if len(tb.stack) < 2 || !tb.stack[1].isHTMLNamed("body") || tb.onStack("template") {
			return false
		}
		tb.framesetOk = false
		if body := tb.getFromStack("body"); body != nil {
			jpMergeAttributes(t, body)
		}
	case "frameset":
		if len(tb.stack) < 2 || !tb.stack[1].isHTMLNamed("body") {
			return false
		}
		if !tb.framesetOk {
			return false
		}
		second := tb.stack[1]
		if second.parent != nil {
			second.detach()
		}
		for len(tb.stack) > 1 {
			tb.stack = tb.stack[:len(tb.stack)-1]
		}
		tb.insertElementFor(t)
		tb.transition(stInFrameset)
	case "form":
		if tb.formEl != nil && !tb.isParsingTemplateContents() {
			return false
		}
		if tb.inButtonScope("p") {
			tb.closeElement("p")
		}
		tb.insertFormElement(t, true)
	case "plaintext":
		if tb.inButtonScope("p") {
			tb.processEndTag("p")
		}
		tb.insertElementFor(t)
		tb.tk.transition(tsPlaintext)
	case "button":
		if tb.inButtonScope("button") {
			tb.processEndTag("button")
			tb.process(t)
		} else {
			tb.reconstructFormattingElements()
			tb.insertElementFor(t)
			tb.framesetOk = false
		}
	case "nobr":
		tb.reconstructFormattingElements()
		if tb.inScope("nobr") {
			tb.processEndTag("nobr")
			tb.reconstructFormattingElements()
		}
		el := tb.insertElementFor(t)
		tb.pushActiveFormattingElements(el)
	case "table":
		if !tb.doc.quirks && tb.inButtonScope("p") {
			tb.processEndTag("p")
		}
		tb.insertElementFor(t)
		tb.framesetOk = false
		tb.transition(stInTable)
	case "input":
		if tb.fragmentContextIs("select") {
			return false
		}
		if tb.inScope("select") {
			tb.popStackToClose("select")
		}
		tb.reconstructFormattingElements()
		el := tb.insertEmptyElementFor(t)
		if !jpEqualFold(el.attrOf("type"), "hidden") {
			tb.framesetOk = false
		}
	case "hr":
		if tb.inButtonScope("p") {
			tb.processEndTag("p")
		}
		if tb.inScope("select") {
			tb.generateImpliedEndTags()
		}
		tb.insertEmptyElementFor(t)
		tb.framesetOk = false
	case "image":
		// Jsoup 用 getFromStack("svg") 只查 HTML 命名空间，SVG 里的 svg 查不到，所以总是改成 img
		return tb.process(t.setName("img"))
	case "textarea":
		tb.tk.ignoreLeadingLf()
		tb.framesetOk = false
		st, ok := jpTextState(name, jpNsHTML)
		tb.handleTextState(t, st, ok)
	case "xmp":
		if tb.inButtonScope("p") {
			tb.processEndTag("p")
		}
		tb.reconstructFormattingElements()
		tb.framesetOk = false
		st, ok := jpTextState(name, jpNsHTML)
		tb.handleTextState(t, st, ok)
	case "iframe":
		tb.framesetOk = false
		st, ok := jpTextState(name, jpNsHTML)
		tb.handleTextState(t, st, ok)
	case "noembed":
		st, ok := jpTextState(name, jpNsHTML)
		tb.handleTextState(t, st, ok)
	case "noscript":
		tb.reconstructFormattingElements()
		tb.startNoscript(t)
	case "select":
		if tb.fragmentContextIs("select") {
			return false
		}
		if tb.inScope("select") {
			tb.popStackToClose("select")
			break
		}
		tb.reconstructFormattingElements()
		tb.insertElementFor(t)
		tb.framesetOk = false
	case "math":
		tb.reconstructFormattingElements()
		tb.insertForeignElementFor(t, jpNsMath)
	case "svg":
		tb.reconstructFormattingElements()
		tb.insertForeignElementFor(t, jpNsSVG)
	case "h1", "h2", "h3", "h4", "h5", "h6":
		if tb.inButtonScope("p") {
			tb.processEndTag("p")
		}
		if tb.hasCurrentElement() && jpHeadings[tb.currentElement().norm] {
			tb.pop()
		}
		tb.insertElementFor(t)
	case "pre", "listing":
		if tb.inButtonScope("p") {
			tb.processEndTag("p")
		}
		tb.insertElementFor(t)
		tb.tk.ignoreLeadingLf()
		tb.framesetOk = false
	case "dd", "dt":
		tb.framesetOk = false
		bottom := len(tb.stack) - 1
		upper := 0
		if bottom >= 24 {
			upper = bottom - 24
		}
		for i := bottom; i >= upper; i-- {
			el := tb.stack[i]
			if jpDdDt[el.norm] {
				tb.processEndTag(el.norm)
				break
			}
			if tb.isSpecial(el) && !jpLiBreakers[el.norm] {
				break
			}
		}
		if tb.inButtonScope("p") {
			tb.processEndTag("p")
		}
		tb.insertElementFor(t)
	case "option":
		if tb.inScope("select") {
			tb.generateImpliedEndTagsExcept("optgroup")
		} else if tb.currentElementIs("option") {
			tb.processEndTag("option")
		}
		tb.reconstructFormattingElements()
		tb.insertElementFor(t)
	case "optgroup":
		if tb.inScope("select") {
			tb.generateImpliedEndTags()
		} else if tb.currentElementIs("option") {
			tb.processEndTag("option")
		}
		tb.reconstructFormattingElements()
		tb.insertElementFor(t)
	case "rb", "rtc":
		if tb.inScope("ruby") {
			tb.generateImpliedEndTags()
		}
		tb.insertElementFor(t)
	case "rp", "rt":
		if tb.inScope("ruby") {
			tb.generateImpliedEndTagsExcept("rtc")
		}
		tb.insertElementFor(t)
	case "area", "br", "embed", "img", "keygen", "wbr":
		tb.reconstructFormattingElements()
		tb.insertEmptyElementFor(t)
		tb.framesetOk = false
	case "b", "big", "code", "em", "font", "i", "s", "small", "strike", "strong", "tt", "u":
		tb.reconstructFormattingElements()
		el := tb.insertElementFor(t)
		tb.pushActiveFormattingElements(el)
	default:
		if jpInBodyStartToHead[name] {
			return tb.processState(stInHead, t)
		}
		st, hasText := jpTextState(name, jpNsHTML)
		switch {
		case hasText:
			tb.handleTextState(t, st, true)
		case jpInBodyStartPClosers[name]:
			if tb.inButtonScope("p") {
				tb.processEndTag("p")
			}
			tb.insertElementFor(t)
		case jpApplets[name]:
			tb.reconstructFormattingElements()
			tb.insertElementFor(t)
			tb.insertMarkerToFormattingElements()
			tb.framesetOk = false
		case jpMediaTags[name]:
			tb.insertEmptyElementFor(t)
		case jpInBodyStartDrop[name]:
			return false
		default:
			tb.reconstructFormattingElements()
			tb.insertElementFor(t)
		}
	}
	return true
}

func (tb *jpBuilder) inBodyEndTag(t *jpToken) bool {
	name := t.norm
	switch name {
	case "template":
		tb.processState(stInHead, t)
	case "sarcasm", "span":
		return tb.anyOtherEndTag(t)
	case "li":
		if !tb.inListItemScope(name) {
			return false
		}
		tb.generateImpliedEndTagsExcept(name)
		tb.popStackToClose(name)
	case "body":
		if !tb.inScope("body") {
			return false
		}
		tb.transition(stAfterBody)
	case "html":
		if !tb.onStack("body") {
			return false
		}
		tb.transition(stAfterBody)
		return tb.process(t)
	case "form":
		if !tb.isParsingTemplateContents() {
			currentForm := tb.formEl
			tb.formEl = nil
			if currentForm == nil || !tb.inScope(name) {
				return false
			}
			tb.generateImpliedEndTags()
			tb.removeFromStack(currentForm)
		} else {
			if !tb.inScope(name) {
				return false
			}
			tb.generateImpliedEndTags()
			tb.popStackToClose(name)
		}
	case "p":
		if !tb.inButtonScope(name) {
			tb.processStartTag(name)
			return tb.process(t)
		}
		tb.generateImpliedEndTagsExcept(name)
		tb.popStackToClose(name)
	case "dd", "dt":
		if !tb.inScope(name) {
			return false
		}
		tb.generateImpliedEndTagsExcept(name)
		tb.popStackToClose(name)
	case "h1", "h2", "h3", "h4", "h5", "h6":
		if !tb.hasHeadingInScope() {
			return false
		}
		tb.generateImpliedEndTagsExcept(name)
		tb.popStackToCloseSet(jpHeadings)
	case "br":
		tb.processStartTag("br")
		return false
	default:
		switch {
		case jpAdoptionFormatters[name]:
			return tb.inBodyEndTagAdoption(t)
		case jpInBodyEndClosers[name]:
			if !tb.inScope(name) {
				return false
			}
			tb.generateImpliedEndTags()
			tb.popStackToClose(name)
		case jpApplets[name]:
			// Jsoup 这里写的是 inScope("name")（字面量），照搬
			if !tb.inScope("name") {
				if !tb.inScope(name) {
					return false
				}
				tb.generateImpliedEndTags()
				tb.popStackToClose(name)
				tb.clearFormattingElementsToLastMarker()
			}
		default:
			return tb.anyOtherEndTag(t)
		}
	}
	return true
}

func (tb *jpBuilder) anyOtherEndTag(t *jpToken) bool {
	name := t.norm
	if tb.getFromStack(name) == nil {
		return false
	}
	for pos := len(tb.stack) - 1; pos >= 0; pos-- {
		node := tb.stack[pos]
		if node.norm == name {
			tb.generateImpliedEndTagsExcept(name)
			tb.popStackToClose(name)
			break
		}
		if tb.isSpecial(node) {
			return false
		}
	}
	return true
}

// inBodyEndTagAdoption 对应 adoption agency 算法（Jsoup 的实现，外层最多 8 轮）。
func (tb *jpBuilder) inBodyEndTagAdoption(t *jpToken) bool {
	subject := t.norm
	if tb.currentElementIs(subject) && !tb.isInActiveFormattingElements(tb.currentElement()) {
		tb.pop()
		return true
	}
	for outer := 0; outer < 8; outer++ {
		formatEl := tb.getActiveFormattingElement(subject)
		if formatEl == nil {
			return tb.anyOtherEndTag(t)
		}
		formatPos := -1
		for i := len(tb.stack) - 1; i >= 0; i-- {
			if tb.stack[i] == formatEl {
				formatPos = i
				break
			}
		}
		if formatPos == -1 {
			tb.removeFromActiveFormattingElements(formatEl)
			return true
		}
		if !tb.inScopeEl(formatEl) {
			return false
		}
		var furthest *jpNode
		blockPos := formatPos + 1
		for ; blockPos < len(tb.stack); blockPos++ {
			if el := tb.stack[blockPos]; tb.isSpecial(el) {
				furthest = el
				break
			}
		}
		if furthest == nil {
			for tb.currentElement() != formatEl {
				tb.pop()
			}
			tb.pop()
			tb.removeFromActiveFormattingElements(formatEl)
			return true
		}
		if formatPos == 0 {
			return true
		}
		commonAncestor := tb.stack[formatPos-1]
		bookmark := formatEl
		lastNode := furthest
		inner := 0
		for nodePos := blockPos - 1; ; nodePos-- {
			inner++
			if nodePos < 0 || nodePos >= len(tb.stack) {
				return true
			}
			node := tb.stack[nodePos]
			if node == formatEl {
				break
			}
			if inner > 3 {
				tb.removeFromActiveFormattingElements(node)
			}
			if !tb.isInActiveFormattingElements(node) {
				tb.removeFromStack(node)
				continue
			}
			replacement := tb.recreateElement(node)
			tb.replaceActiveFormattingElement(node, replacement)
			tb.stack[nodePos] = replacement
			node = replacement
			if lastNode == furthest {
				bookmark = node
			}
			node.appendChild(lastNode)
			lastNode = node
		}
		tb.insertAdopted(lastNode, commonAncestor)
		replacement := tb.recreateElement(formatEl)
		replacement.appendChildren(furthest.children)
		furthest.appendChild(replacement)
		tb.replaceFormattingElement(formatEl, replacement, bookmark)
		tb.removeFromStack(formatEl)
		tb.insertOnStackAfter(furthest, replacement)
	}
	return true
}

func (tb *jpBuilder) sText(t *jpToken) bool {
	switch {
	case t.isCharacter():
		tb.insertCharacterNode(t)
	case t.isEOF():
		tb.pop()
		tb.transition(tb.origState)
		if tb.state == stText {
			tb.transition(stInBody)
		}
		return tb.process(t)
	case t.isEndTag():
		tb.pop()
		tb.transition(tb.origState)
	}
	return true
}

func (tb *jpBuilder) sInTable(t *jpToken) bool {
	anythingElse := func() bool {
		tb.processWithFosterInserts(t)
		return true
	}
	switch {
	case t.isCharacter() && tb.hasCurrentElement() && jpTableFoster[tb.currentElement().norm]:
		tb.pending = tb.pending[:0]
		tb.markInsertionMode()
		tb.transition(stInTableText)
		return tb.process(t)
	case t.isComment():
		tb.insertCommentNode(t)
		return true
	case t.isDoctype():
		return false
	case t.isStartTag():
		name := t.norm
		switch {
		case name == "caption":
			tb.clearStackToTableContext()
			tb.insertMarkerToFormattingElements()
			tb.insertElementFor(t)
			tb.transition(stInCaption)
		case name == "colgroup":
			tb.clearStackToTableContext()
			tb.insertElementFor(t)
			tb.transition(stInColumnGroup)
		case name == "col":
			tb.clearStackToTableContext()
			tb.processStartTag("colgroup")
			return tb.process(t)
		case jpTableToBody[name]:
			tb.clearStackToTableContext()
			tb.insertElementFor(t)
			tb.transition(stInTableBody)
		case jpTableAddBody[name]:
			tb.clearStackToTableContext()
			tb.processStartTag("tbody")
			return tb.process(t)
		case name == "table":
			if !tb.inTableScope(name) {
				return false
			}
			tb.popStackToClose(name)
			if !tb.resetInsertionMode() {
				tb.insertElementFor(t)
				return true
			}
			return tb.process(t)
		case jpTableToHead[name]:
			return tb.processState(stInHead, t)
		case name == "noscript":
			tb.startNoscript(t)
		case name == "input":
			if !(t.hasAttributes() && jpEqualFold(t.attrGet("type"), "hidden")) {
				return anythingElse()
			}
			tb.insertEmptyElementFor(t)
		case name == "form":
			if tb.formEl != nil && !tb.isParsingTemplateContents() {
				return false
			}
			tb.insertFormElement(t, false)
		default:
			return anythingElse()
		}
		return true
	case t.isEndTag():
		name := t.norm
		switch {
		case name == "table":
			if !tb.inTableScope(name) {
				return false
			}
			tb.popStackToClose("table")
			tb.resetInsertionMode()
		case jpTableEndErr[name]:
			return false
		case name == "template":
			tb.processState(stInHead, t)
		default:
			return anythingElse()
		}
		return true
	case t.isEOF():
		return tb.processState(stInBody, t)
	}
	return anythingElse()
}

func (tb *jpBuilder) sInTableText(t *jpToken) bool {
	if t.isCharacter() {
		t.normalizeNulls(false)
		if !t.data.isEmpty() {
			cp := &jpToken{typ: jtChar, hasNull: t.hasNull, isCData: t.isCData}
			cp.data.set(t.data.val())
			tb.pending = append(tb.pending, cp)
		}
		return true
	}
	if len(tb.pending) > 0 {
		for _, c := range tb.pending {
			if !jpIsWhitespaceToken(c) {
				tb.processWithFosterInserts(c)
			} else {
				tb.insertCharacterNode(c)
			}
		}
		tb.pending = tb.pending[:0]
	}
	tb.transition(tb.origState)
	return tb.process(t)
}

func (tb *jpBuilder) sInCaption(t *jpToken) bool {
	switch {
	case t.isEndTag() && t.norm == "caption":
		if !tb.inTableScope("caption") {
			return false
		}
		tb.generateImpliedEndTags()
		tb.popStackToClose("caption")
		tb.clearFormattingElementsToLastMarker()
		tb.transition(stInTable)
	case t.isStartTag() && jpCellCol[t.norm] || t.isEndTag() && t.norm == "table":
		if !tb.inTableScope("caption") {
			return false
		}
		tb.generateImpliedEndTagsThorough(false)
		tb.popStackToClose("caption")
		tb.clearFormattingElementsToLastMarker()
		tb.transition(stInTable)
		tb.sInTable(t)
	case t.isEndTag() && jpCaptionIgnore[t.norm]:
		return false
	default:
		return tb.processState(stInBody, t)
	}
	return true
}

func (tb *jpBuilder) sInColumnGroup(t *jpToken) bool {
	anythingElse := func() bool {
		if !tb.currentElementIs("colgroup") {
			return false
		}
		tb.pop()
		tb.transition(stInTable)
		tb.process(t)
		return true
	}
	if jpIsWhitespaceToken(t) {
		tb.insertCharacterNode(t)
		return true
	}
	switch t.typ {
	case jtComment:
		tb.insertCommentNode(t)
	case jtDoctype:
	case jtStart:
		switch t.norm {
		case "html":
			return tb.processState(stInBody, t)
		case "col":
			tb.insertEmptyElementFor(t)
		case "template":
			tb.processState(stInHead, t)
		default:
			return anythingElse()
		}
	case jtEnd:
		switch t.norm {
		case "colgroup":
			if !tb.currentElementIs("colgroup") {
				return false
			}
			tb.pop()
			tb.transition(stInTable)
		case "col":
			return false
		case "template":
			tb.processState(stInHead, t)
		default:
			return anythingElse()
		}
	case jtEOF:
		return tb.processState(stInBody, t)
	default:
		return anythingElse()
	}
	return true
}

func (tb *jpBuilder) sInTableBody(t *jpToken) bool {
	anythingElse := func() bool { return tb.processState(stInTable, t) }
	exitTableBody := func() bool {
		if !(tb.inTableScope("tbody") || tb.inTableScope("thead") || tb.inTableScope("tfoot")) {
			return false
		}
		tb.clearStackToTableBodyContext()
		tb.processEndTag(tb.currentElement().norm)
		return tb.process(t)
	}
	switch t.typ {
	case jtStart:
		name := t.norm
		switch {
		case name == "tr":
			tb.clearStackToTableBodyContext()
			tb.insertElementFor(t)
			tb.transition(stInRow)
		case jpCellNames[name]:
			tb.processStartTag("tr")
			return tb.process(t)
		case jpTableBodyExit[name]:
			return exitTableBody()
		default:
			return anythingElse()
		}
	case jtEnd:
		name := t.norm
		switch {
		case jpTableEndIgnore[name]:
			if !tb.inTableScope(name) {
				return false
			}
			tb.clearStackToTableBodyContext()
			tb.pop()
			tb.transition(stInTable)
		case name == "table":
			return exitTableBody()
		case jpTableBodyEndIgnore[name]:
			return false
		default:
			return anythingElse()
		}
	default:
		return anythingElse()
	}
	return true
}

func (tb *jpBuilder) sInRow(t *jpToken) bool {
	anythingElse := func() bool { return tb.processState(stInTable, t) }
	switch {
	case t.isStartTag():
		name := t.norm
		switch {
		case jpCellNames[name]:
			tb.clearStackToTableRowContext()
			tb.insertElementFor(t)
			tb.transition(stInCell)
			tb.insertMarkerToFormattingElements()
		case jpRowMissing[name]:
			if !tb.inTableScope("tr") {
				return false
			}
			tb.clearStackToTableRowContext()
			tb.pop()
			tb.transition(stInTableBody)
			return tb.process(t)
		default:
			return anythingElse()
		}
	case t.isEndTag():
		name := t.norm
		switch {
		case name == "tr":
			if !tb.inTableScope(name) {
				return false
			}
			tb.clearStackToTableRowContext()
			tb.pop()
			tb.transition(stInTableBody)
		case name == "table":
			if !tb.inTableScope("tr") {
				return false
			}
			tb.clearStackToTableRowContext()
			tb.pop()
			tb.transition(stInTableBody)
			return tb.process(t)
		case jpTableToBody[name]:
			if !tb.inTableScope(name) {
				return false
			}
			if !tb.inTableScope("tr") {
				return false
			}
			tb.clearStackToTableRowContext()
			tb.pop()
			tb.transition(stInTableBody)
			return tb.process(t)
		case jpRowIgnore[name]:
			return false
		default:
			return anythingElse()
		}
	default:
		return anythingElse()
	}
	return true
}

func (tb *jpBuilder) sInCell(t *jpToken) bool {
	anythingElse := func() bool { return tb.processState(stInBody, t) }
	closeCell := func() {
		if tb.inTableScope("td") {
			tb.processEndTag("td")
		} else {
			tb.processEndTag("th")
		}
	}
	switch {
	case t.isEndTag():
		name := t.norm
		switch {
		case jpCellNames[name]:
			if !tb.inTableScope(name) {
				tb.transition(stInRow)
				return false
			}
			tb.generateImpliedEndTags()
			tb.popStackToClose(name)
			tb.clearFormattingElementsToLastMarker()
			tb.transition(stInRow)
		case jpCellBody[name]:
			return false
		case jpCellTable[name]:
			if !tb.inTableScope(name) {
				return false
			}
			closeCell()
			return tb.process(t)
		default:
			return anythingElse()
		}
	case t.isStartTag() && jpCellCol[t.norm]:
		if !(tb.inTableScope("td") || tb.inTableScope("th")) {
			return false
		}
		closeCell()
		return tb.process(t)
	default:
		return anythingElse()
	}
	return true
}

func (tb *jpBuilder) sInTemplate(t *jpToken) bool {
	switch t.typ {
	case jtChar, jtComment, jtDoctype:
		tb.processState(stInBody, t)
	case jtStart:
		name := t.norm
		switch {
		case jpTemplateToHead[name]:
			tb.processState(stInHead, t)
		case jpTemplateToTable[name]:
			tb.popTemplateMode()
			tb.pushTemplateMode(stInTable)
			tb.transition(stInTable)
			return tb.process(t)
		case name == "col":
			tb.popTemplateMode()
			tb.pushTemplateMode(stInColumnGroup)
			tb.transition(stInColumnGroup)
			return tb.process(t)
		case name == "tr":
			tb.popTemplateMode()
			tb.pushTemplateMode(stInTableBody)
			tb.transition(stInTableBody)
			return tb.process(t)
		case name == "td" || name == "th":
			tb.popTemplateMode()
			tb.pushTemplateMode(stInRow)
			tb.transition(stInRow)
			return tb.process(t)
		default:
			tb.popTemplateMode()
			tb.pushTemplateMode(stInBody)
			tb.transition(stInBody)
			return tb.process(t)
		}
	case jtEnd:
		if t.norm != "template" {
			return false
		}
		tb.processState(stInHead, t)
	case jtEOF:
		if !tb.onStack("template") {
			return true
		}
		for tb.onStack("template") {
			tb.popStackToClose("template")
			tb.clearFormattingElementsToLastMarker()
			tb.popTemplateMode()
			tb.resetInsertionMode()
		}
		return tb.process(t)
	}
	return true
}

func (tb *jpBuilder) sAfterBody(t *jpToken) bool {
	html := tb.getFromStack("html")
	switch {
	case jpIsWhitespaceToken(t):
		// 超出规范：body 还在栈上，但空白要放到 html 节点里（即 </body> 之后）
		if html != nil {
			tb.insertCharacterToElement(t, html)
		} else {
			tb.processState(stInBody, t)
		}
	case t.isComment():
		if html != nil {
			tb.insertCommentNodeTo(t, html)
		} else {
			tb.insertCommentNode(t)
		}
	case t.isDoctype():
		return false
	case t.isStartTag() && t.norm == "html":
		return tb.processState(stInBody, t)
	case t.isEndTag() && t.norm == "html":
		if tb.isFragmentParsing() {
			return false
		}
		tb.transition(stAfterAfterBody)
	case t.isEOF():
	default:
		tb.resetBody()
		return tb.process(t)
	}
	return true
}

func (tb *jpBuilder) processFramesetCharacters(t *jpToken) {
	data := t.charData()
	if jpIsBlank(data) {
		tb.insertCharacterNode(t)
		return
	}
	var ws strings.Builder
	for _, c := range data {
		if jpIsWS(c) {
			ws.WriteRune(c)
		}
	}
	if ws.Len() > 0 {
		t.data.set(ws.String())
		t.hasNull = false
		tb.insertCharacterNode(t)
	}
}

func (tb *jpBuilder) sInFrameset(t *jpToken) bool {
	switch {
	case t.isCharacter():
		tb.processFramesetCharacters(t)
	case t.isComment():
		tb.insertCommentNode(t)
	case t.isDoctype():
		return false
	case t.isStartTag():
		switch t.norm {
		case "html":
			return tb.processState(stInBody, t)
		case "frameset":
			tb.insertElementFor(t)
		case "frame":
			tb.insertEmptyElementFor(t)
		case "noframes":
			return tb.processState(stInHead, t)
		default:
			return false
		}
	case t.isEndTag() && t.norm == "frameset":
		if !tb.currentElementIs("frameset") {
			return false
		}
		tb.pop()
		if !tb.isFragmentParsing() && !tb.currentElementIs("frameset") {
			tb.transition(stAfterFrameset)
		}
	case t.isEOF():
		if !tb.currentElementIs("html") {
			return true
		}
	default:
		return false
	}
	return true
}

func (tb *jpBuilder) sAfterFrameset(t *jpToken) bool {
	switch {
	case t.isCharacter():
		tb.processFramesetCharacters(t)
	case t.isComment():
		tb.insertCommentNode(t)
	case t.isDoctype():
		return false
	case t.isStartTag() && t.norm == "html":
		return tb.processState(stInBody, t)
	case t.isEndTag() && t.norm == "html":
		tb.transition(stAfterAfterFrameset)
	case t.isStartTag() && t.norm == "noframes":
		return tb.processState(stInHead, t)
	case t.isEOF():
	default:
		return false
	}
	return true
}

func (tb *jpBuilder) sAfterAfterBody(t *jpToken) bool {
	switch {
	case t.isComment():
		tb.insertCommentNodeTo(t, tb.doc)
	case t.isDoctype() || (t.isStartTag() && t.norm == "html"):
		return tb.processState(stInBody, t)
	case jpIsWhitespaceToken(t):
		// 超出规范：body 和 html 还在栈上，但空白放到 </html> 之后（文档层）
		tb.insertCharacterToElement(t, tb.doc)
	case t.isEOF():
	default:
		tb.resetBody()
		return tb.process(t)
	}
	return true
}

func (tb *jpBuilder) sAfterAfterFrameset(t *jpToken) bool {
	switch {
	case t.isComment():
		tb.insertCommentNodeTo(t, tb.doc)
	case t.isDoctype() || jpIsWhitespaceToken(t) || (t.isStartTag() && t.norm == "html"):
		return tb.processState(stInBody, t)
	case t.isEOF():
	case t.isStartTag() && t.norm == "noframes":
		return tb.processState(stInHead, t)
	default:
		return false
	}
	return true
}

func (tb *jpBuilder) sForeign(t *jpToken) bool {
	switch t.typ {
	case jtChar:
		disable := tb.framesetOk && !jpIsBlank(strings.ReplaceAll(t.charData(), "\x00", ""))
		tb.insertCharacterNodeR(t, true)
		if disable {
			tb.framesetOk = false
		}
	case jtComment:
		tb.insertCommentNode(t)
	case jtDoctype:
	case jtStart:
		if jpForeignToHTML[t.norm] {
			return tb.breakoutToHTML(t)
		}
		if t.norm == "font" && (t.hasAttrIgnoreCase("color") || t.hasAttrIgnoreCase("face") || t.hasAttrIgnoreCase("size")) {
			return tb.breakoutToHTML(t)
		}
		ns := tb.currentElNs()
		tb.insertForeignElementFor(t, ns)
		if ns == jpNsSVG && t.norm == "script" {
			tb.tk.transition(tsScriptData)
		}
	case jtEnd:
		if t.norm == "br" || t.norm == "p" {
			return tb.breakoutToHTML(t)
		}
		if t.norm == "script" && tb.currentElementIsNS("script", jpNsSVG) {
			tb.pop()
			return true
		}
		i := len(tb.stack) - 1
		el := tb.stack[i]
		for i != 0 {
			if el.norm == t.norm {
				tb.popStackToCloseAnyNamespace(el.norm)
				return true
			}
			i--
			el = tb.stack[i]
			if el.isHTML() {
				return tb.processState(tb.state, t)
			}
		}
	}
	return true
}

func (tb *jpBuilder) breakoutToHTML(t *jpToken) bool {
	for len(tb.stack) > 0 {
		cur := tb.currentElement()
		if cur.isHTML() || jpIsMathmlTextIntegration(cur) || jpIsHTMLIntegration(cur) {
			break
		}
		tb.pop()
	}
	return tb.processState(tb.state, t)
}
