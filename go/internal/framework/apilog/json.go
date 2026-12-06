package apilog

import (
	"errors"
	"math"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf16"
	"unicode/utf8"

	"yudao-server-family/go/internal/framework/javajson"
)

// 本文件按 Jackson 2.21.4 的默认配置（固定 Java 的 Spring ObjectMapper 没有改动解析与输出特性）解析 JSON 成树、
// 删除敏感字段再紧凑输出，对应 ApiAccessLogFilter#sanitizeJson。用例来自 Jackson 实跑（probe_test.go 的 TestSanitizeJSONMatchesJackson）：
//   - 只读根值，之后的内容不再解析（FAIL_ON_TRAILING_TOKENS 关闭），但根值是数字或 true/false/null 时后面须是空白；
//   - 空白只认空格、\t、\n、\r；不认注释、单引号、未加引号的键、尾逗号、前导零、+1、.5、1.、NaN；
//   - 重复的键保留第一次出现的位置、取最后的值（ObjectNode 用 LinkedHashMap）；
//   - 整数原样输出（-0 输出 0）；浮点按 double 解析后用 Java Double.toString 的格式输出，溢出为 "Infinity" 字符串；
//   - 字符串只转义 "、\ 与小于 0x20 的控制字符（\b \t \n \f \r，其余 \u00XX 大写十六进制），其它字符原样；
//     落单的代理项按 UTF-8 编码时成为 ?（Java String#getBytes 的替换字符）。

const (
	jacksonMaxDepth     = 1000
	jacksonMaxNumberLen = 1000
	jacksonMaxNameLen   = 50_000
	jacksonMaxStringLen = 20_000_000
)

var errJSON = errors.New("JSON 格式不正确")

type jsonKind byte

const (
	jsonObject jsonKind = iota
	jsonArray
	jsonString
	jsonNumber // text 是输出文本
	jsonRaw    // true、false、null、"Infinity" 等直接输出的文本
)

type jsonNode struct {
	kind  jsonKind
	text  string
	keys  []string
	items []*jsonNode
}

type jsonParser struct {
	src   []rune
	pos   int
	depth int
}

// decodeJavaUTF8 按 Java InputStreamReader（UTF-8）把字节读成字符串：非法字节逐个替换为 U+FFFD。
func decodeJavaUTF8(body []byte) []rune {
	runes := make([]rune, 0, len(body))
	for len(body) > 0 {
		r, size := utf8.DecodeRune(body)
		runes = append(runes, r) // 非法字节 DecodeRune 返回 RuneError、长度 1
		body = body[size:]
	}
	return runes
}

// SanitizeJSON 对应 ApiAccessLogFilter#sanitizeJson(String, String[])：body 为空或解析失败返回 nil，否则递归删除
// 默认与 extra 里的键后紧凑输出。
func SanitizeJSON(body []byte, extra []string) *string {
	if len(body) == 0 {
		return nil
	}
	p := &jsonParser{src: decodeJavaUTF8(body)}
	root, err := p.parseRoot()
	if err != nil || root == nil {
		return nil
	}
	sanitizeNode(root, extra)
	var builder strings.Builder
	writeNode(&builder, root)
	text := builder.String()
	return &text
}

func sanitizeNode(node *jsonNode, extra []string) {
	switch node.kind {
	case jsonArray:
		for _, item := range node.items {
			sanitizeNode(item, extra)
		}
	case jsonObject:
		keys, items := node.keys[:0], node.items[:0]
		for i, key := range node.keys {
			if isSanitizeKey(key, extra) {
				continue
			}
			sanitizeNode(node.items[i], extra)
			keys, items = append(keys, key), append(items, node.items[i])
		}
		node.keys, node.items = keys, items
	}
}

func (p *jsonParser) parseRoot() (*jsonNode, error) {
	if !p.skipWS() {
		return nil, errJSON // 没有内容：No content to map due to end-of-input
	}
	node, err := p.parseValue()
	if err != nil {
		return nil, err
	}
	// ReaderBasedJsonParser#_verifyRootSpace：根值是数字、true、false、null 时后面必须是空白或结束
	if (node.kind == jsonNumber || node.kind == jsonRaw) && p.pos < len(p.src) && !isJacksonSpace(p.src[p.pos]) {
		return nil, errJSON
	}
	return node, nil
}

func isJacksonSpace(r rune) bool {
	return r == ' ' || r == '\t' || r == '\n' || r == '\r'
}

// skipWS 跳过空白，返回是否还有字符；遇到其它不大于 0x20 的字符时视为错误（返回 true，由调用方报错）。
func (p *jsonParser) skipWS() bool {
	for p.pos < len(p.src) && isJacksonSpace(p.src[p.pos]) {
		p.pos++
	}
	return p.pos < len(p.src)
}

func (p *jsonParser) parseValue() (*jsonNode, error) {
	if p.pos >= len(p.src) {
		return nil, errJSON
	}
	switch r := p.src[p.pos]; {
	case r == '{':
		return p.parseObject()
	case r == '[':
		return p.parseArray()
	case r == '"':
		text, err := p.parseString(jacksonMaxStringLen)
		if err != nil {
			return nil, err
		}
		return &jsonNode{kind: jsonString, text: text}, nil
	case r == 't':
		return p.parseLiteral("true")
	case r == 'f':
		return p.parseLiteral("false")
	case r == 'n':
		return p.parseLiteral("null")
	case r == '-' || (r >= '0' && r <= '9'):
		return p.parseNumber()
	}
	return nil, errJSON
}

func (p *jsonParser) enter() error {
	p.depth++
	if p.depth > jacksonMaxDepth {
		return errJSON
	}
	return nil
}

func (p *jsonParser) parseObject() (*jsonNode, error) {
	if err := p.enter(); err != nil {
		return nil, err
	}
	defer func() { p.depth-- }()
	p.pos++ // {
	node := &jsonNode{kind: jsonObject}
	if !p.skipWS() {
		return nil, errJSON
	}
	if p.src[p.pos] == '}' {
		p.pos++
		return node, nil
	}
	index := map[string]int{}
	for {
		if !p.skipWS() || p.src[p.pos] != '"' {
			return nil, errJSON
		}
		key, err := p.parseString(jacksonMaxNameLen)
		if err != nil {
			return nil, err
		}
		if !p.skipWS() || p.src[p.pos] != ':' {
			return nil, errJSON
		}
		p.pos++
		if !p.skipWS() {
			return nil, errJSON
		}
		value, err := p.parseValue()
		if err != nil {
			return nil, err
		}
		if i, ok := index[key]; ok {
			node.items[i] = value // LinkedHashMap#put：位置不变，值替换
		} else {
			index[key] = len(node.keys)
			node.keys = append(node.keys, key)
			node.items = append(node.items, value)
		}
		if !p.skipWS() {
			return nil, errJSON
		}
		switch p.src[p.pos] {
		case ',':
			p.pos++
		case '}':
			p.pos++
			return node, nil
		default:
			return nil, errJSON
		}
	}
}

func (p *jsonParser) parseArray() (*jsonNode, error) {
	if err := p.enter(); err != nil {
		return nil, err
	}
	defer func() { p.depth-- }()
	p.pos++ // [
	node := &jsonNode{kind: jsonArray}
	if !p.skipWS() {
		return nil, errJSON
	}
	if p.src[p.pos] == ']' {
		p.pos++
		return node, nil
	}
	for {
		if !p.skipWS() {
			return nil, errJSON
		}
		value, err := p.parseValue()
		if err != nil {
			return nil, err
		}
		node.items = append(node.items, value)
		if !p.skipWS() {
			return nil, errJSON
		}
		switch p.src[p.pos] {
		case ',':
			p.pos++
		case ']':
			p.pos++
			return node, nil
		default:
			return nil, errJSON
		}
	}
}

// parseLiteral true/false/null：之后紧跟 Java 标识符字符时报 Unrecognized token。
func (p *jsonParser) parseLiteral(word string) (*jsonNode, error) {
	end := p.pos + len(word)
	if end > len(p.src) || string(p.src[p.pos:end]) != word {
		return nil, errJSON
	}
	if end < len(p.src) && javaIdentifierPart(p.src[end]) {
		return nil, errJSON
	}
	p.pos = end
	return &jsonNode{kind: jsonRaw, text: word}, nil
}

// javaIdentifierPart Java Character#isJavaIdentifierPart。
func javaIdentifierPart(r rune) bool {
	switch {
	case r == '$' || r == '_':
		return true
	case r <= 0x08 || (r >= 0x0E && r <= 0x1B) || (r >= 0x7F && r <= 0x9F):
		return true // isIdentifierIgnorable
	}
	return unicode.In(r, unicode.L, unicode.Nd, unicode.Nl, unicode.Mn, unicode.Mc, unicode.Pc, unicode.Sc, unicode.Cf)
}

func (p *jsonParser) parseString(limit int) (string, error) {
	p.pos++ // "
	var units []uint16
	for {
		if p.pos >= len(p.src) {
			return "", errJSON
		}
		r := p.src[p.pos]
		p.pos++
		switch {
		case r == '"':
			if len(units) > limit {
				return "", errJSON
			}
			return javaUTF16ToString(units), nil
		case r < 0x20:
			return "", errJSON // 未转义的控制字符
		case r == '\\':
			if p.pos >= len(p.src) {
				return "", errJSON
			}
			escape := p.src[p.pos]
			p.pos++
			switch escape {
			case '"', '\\', '/':
				units = append(units, uint16(escape))
			case 'b':
				units = append(units, '\b')
			case 'f':
				units = append(units, '\f')
			case 'n':
				units = append(units, '\n')
			case 'r':
				units = append(units, '\r')
			case 't':
				units = append(units, '\t')
			case 'u':
				if p.pos+4 > len(p.src) {
					return "", errJSON
				}
				value, err := strconv.ParseUint(string(p.src[p.pos:p.pos+4]), 16, 16)
				if err != nil {
					return "", errJSON
				}
				p.pos += 4
				units = append(units, uint16(value))
			default:
				return "", errJSON
			}
		default:
			units = utf16.AppendRune(units, r)
		}
	}
}

// javaUTF16ToString UTF-16 码元转字符串，落单的代理项按 Java String#getBytes(UTF-8) 写成 ?。
func javaUTF16ToString(units []uint16) string {
	var builder strings.Builder
	for i := 0; i < len(units); i++ {
		unit := units[i]
		switch {
		case utf16.IsSurrogate(rune(unit)) && unit < 0xDC00 && i+1 < len(units) && units[i+1] >= 0xDC00 && units[i+1] <= 0xDFFF:
			builder.WriteRune(utf16.DecodeRune(rune(unit), rune(units[i+1])))
			i++
		case utf16.IsSurrogate(rune(unit)):
			builder.WriteByte('?')
		default:
			builder.WriteRune(rune(unit))
		}
	}
	return builder.String()
}

func (p *jsonParser) digits() int {
	start := p.pos
	for p.pos < len(p.src) && p.src[p.pos] >= '0' && p.src[p.pos] <= '9' {
		p.pos++
	}
	return p.pos - start
}

func (p *jsonParser) parseNumber() (*jsonNode, error) {
	start := p.pos
	negative := p.src[p.pos] == '-'
	if negative {
		p.pos++
	}
	intStart := p.pos
	intLen := p.digits()
	if intLen == 0 || (intLen > 1 && p.src[intStart] == '0') {
		return nil, errJSON
	}
	floating := false
	fracLen, expLen := 0, 0
	if p.pos < len(p.src) && p.src[p.pos] == '.' {
		floating = true
		p.pos++
		if fracLen = p.digits(); fracLen == 0 {
			return nil, errJSON
		}
	}
	if p.pos < len(p.src) && (p.src[p.pos] == 'e' || p.src[p.pos] == 'E') {
		floating = true
		p.pos++
		if p.pos < len(p.src) && (p.src[p.pos] == '+' || p.src[p.pos] == '-') {
			p.pos++
		}
		if expLen = p.digits(); expLen == 0 {
			return nil, errJSON
		}
	}
	if intLen+fracLen+expLen > jacksonMaxNumberLen {
		return nil, errJSON
	}
	literal := string(p.src[start:p.pos])
	if !floating {
		if literal == "-0" {
			literal = "0"
		}
		return &jsonNode{kind: jsonNumber, text: literal}, nil
	}
	value, err := strconv.ParseFloat(literal, 64)
	if err != nil && !errors.Is(err, strconv.ErrRange) {
		return nil, errJSON
	}
	if math.IsInf(value, 0) {
		// Jackson 默认 QUOTE_NON_NUMERIC_NUMBERS：非有限的 double 输出成字符串
		if value > 0 {
			return &jsonNode{kind: jsonRaw, text: `"Infinity"`}, nil
		}
		return &jsonNode{kind: jsonRaw, text: `"-Infinity"`}, nil
	}
	return &jsonNode{kind: jsonNumber, text: javajson.DoubleString(value)}, nil
}

func writeNode(builder *strings.Builder, node *jsonNode) {
	switch node.kind {
	case jsonObject:
		builder.WriteByte('{')
		for i, key := range node.keys {
			if i > 0 {
				builder.WriteByte(',')
			}
			javajson.WriteString(builder, key)
			builder.WriteByte(':')
			writeNode(builder, node.items[i])
		}
		builder.WriteByte('}')
	case jsonArray:
		builder.WriteByte('[')
		for i, item := range node.items {
			if i > 0 {
				builder.WriteByte(',')
			}
			writeNode(builder, item)
		}
		builder.WriteByte(']')
	case jsonString:
		javajson.WriteString(builder, node.text)
	default:
		builder.WriteString(node.text)
	}
}
