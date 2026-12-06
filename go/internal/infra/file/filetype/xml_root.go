package filetype

import (
	"errors"
	"regexp"
	"strings"
	"unicode/utf16"
	"unicode/utf8"
)

// 本文件对应 Tika 的 XmlRootExtractor：Java 用 JDK 内置的 Xerces SAX 解析器（开启命名空间、实体解析器返回空），
// 读到第一个 startElement 就中止，取其 (namespaceURI, localName)。解析器在序言里遇到任何致命错误
// （格式错误的声明、序言里的文本、未绑定的前缀、重复属性等）都不会产生根元素，结果为空。
//
// Go 没有等价的「读到根元素就停」的解析器，这里手写序言与根元素起始标签的解析，错误条件按 Xerces 的行为取舍；
// 字符集处理：BOM、无 BOM 的 UTF-16、`encoding` 声明对 UTF-8 与单字节编码的区分。

var (
	errXMLFatal     = errors.New("filetype: xml fatal error")
	errMalformedXML = errors.New("filetype: malformed character in xml")
)

var xmlDeclEncodingPeek = regexp.MustCompile(`\A<\?xml[ \t\r\n]+version[ \t\r\n]*=[ \t\r\n]*(?:"[^"]*"|'[^']*')[ \t\r\n]+encoding[ \t\r\n]*=[ \t\r\n]*["']([A-Za-z][A-Za-z0-9._-]*)["']`)

// xmlSingleByteEncodings 是 encoding 声明里按「ASCII 兼容、逐字节处理」对待的已知编码（Java 都支持）：
// 根元素名等 ASCII 内容不受影响，非 ASCII 字节通常只出现在注释、属性值里。
var xmlSingleByteEncodings = []string{"us-ascii", "ascii", "latin1", "iso-latin-1", "l1", "cp1252", "cp1251", "cp1250",
	"koi8-r", "koi8-u", "gbk", "gb2312", "gb18030", "big5", "shift_jis", "shift-jis", "sjis", "euc-jp", "euc-kr",
	"windows-31j", "ms932"}

type xmlName struct {
	ns, local string
}

// extractRootElement 对应 XmlRootExtractor.extractRootElement(byte[])：
// 字符转换失败时把数据截成一半重试，直到没有非法字符或数据耗尽。
func extractRootElement(data []byte) (xmlName, bool) {
	for {
		root, err := extractRootOnce(data)
		if errors.Is(err, errMalformedXML) {
			newLen := len(data) / 2
			if newLen%2 == 1 {
				newLen--
			}
			if newLen > 0 {
				data = data[:newLen]
				continue
			}
			return xmlName{}, false
		}
		if err != nil {
			return xmlName{}, false
		}
		return root, true
	}
}

type xmlEncodingKind int

const (
	xmlUTF8 xmlEncodingKind = iota
	xmlUTF16LE
	xmlUTF16BE
	xmlLatin1
)

func isXMLMultiByteEncoding(enc string) bool {
	switch enc {
	case "gbk", "gb2312", "gb18030", "big5", "shift_jis", "shift-jis", "sjis", "euc-jp", "euc-kr", "windows-31j", "ms932":
		return true
	}
	return false
}

// decodeXMLMultiByte 近似解码 GBK、Big5、Shift_JIS、EUC 系列：前导字节加合法尾字节得到一个汉字（取 U+4E00，
// 它是合法的名字字符；非 Shift_JIS 的 A1-A9 前导字节是符号区，取 U+2022），其余高位字节不合法，得到 U+FFFD。根元素与声明都是 ASCII，只有名字里夹杂的高位字节会受影响。
func decodeXMLMultiByte(body []byte, enc string) []rune {
	shiftJIS := enc == "shift_jis" || enc == "shift-jis" || enc == "sjis" || enc == "windows-31j" || enc == "ms932"
	out := make([]rune, 0, len(body))
	for i := 0; i < len(body); i++ {
		b := body[i]
		if b < 0x80 {
			out = append(out, rune(b))
			continue
		}
		lead := b >= 0x81 && b <= 0xFE
		if shiftJIS {
			lead = (b >= 0x81 && b <= 0x9F) || (b >= 0xE0 && b <= 0xFC)
		}
		if lead && i+1 < len(body) && body[i+1] >= 0x40 && body[i+1] != 0x7F && body[i+1] != 0xFF {
			if !shiftJIS && b >= 0xA1 && b <= 0xA9 {
				// 前导字节 A1-A9 是符号区（标点、制表符等），不是名字字符
				out = append(out, 0x2022)
			} else {
				out = append(out, 0x4E00)
			}
			i++
			continue
		}
		out = append(out, utf8.RuneError)
	}
	return out
}

func isXMLSingleByteEncoding(enc string) bool {
	if strings.HasPrefix(enc, "iso-8859-") || strings.HasPrefix(enc, "windows-125") || strings.HasPrefix(enc, "iso8859-") {
		return true
	}
	for _, e := range xmlSingleByteEncodings {
		if enc == e {
			return true
		}
	}
	return false
}

// isXMLUCS4Start 判断前 4 个字节是否是 UCS-4（含 BOM）或 EBCDIC 的 `<?xm` 开头。
func isXMLUCS4Start(d []byte) bool {
	if len(d) < 4 {
		return false
	}
	h := [4]byte{d[0], d[1], d[2], d[3]}
	switch h {
	case [4]byte{0x00, 0x00, 0x00, 0x3C}, [4]byte{0x3C, 0x00, 0x00, 0x00}, [4]byte{0x00, 0x00, 0x3C, 0x00},
		[4]byte{0x00, 0x3C, 0x00, 0x00}, [4]byte{0x00, 0x00, 0xFE, 0xFF}, [4]byte{0xFF, 0xFE, 0x00, 0x00},
		[4]byte{0x4C, 0x6F, 0xA7, 0x94}:
		return true
	}
	return false
}

func extractRootOnce(data []byte) (xmlName, error) {
	kind := xmlUTF8
	body := data
	switch {
	case isXMLUCS4Start(data):
		// UCS-4 / EBCDIC 起始字节：不支持
		return xmlName{}, errXMLFatal
	case len(data) >= 3 && data[0] == 0xEF && data[1] == 0xBB && data[2] == 0xBF:
		body = data[3:]
	case len(data) >= 2 && data[0] == 0xFE && data[1] == 0xFF:
		kind, body = xmlUTF16BE, data[2:]
	case len(data) >= 2 && data[0] == 0xFF && data[1] == 0xFE:
		kind, body = xmlUTF16LE, data[2:]
	case len(data) >= 4 && data[0] == 0x00 && data[1] == 0x3C && data[2] == 0x00 && data[3] == 0x3F:
		kind = xmlUTF16BE
	case len(data) >= 4 && data[0] == 0x3C && data[1] == 0x00 && data[2] == 0x3F && data[3] == 0x00:
		kind = xmlUTF16LE
	}

	declEnc := ""
	if kind == xmlUTF8 {
		head := body
		if len(head) > 300 {
			head = head[:300]
		}
		if m := xmlDeclEncodingPeek.FindSubmatch(head); m != nil {
			declEnc = strings.ToLower(string(m[1]))
			if isXMLSingleByteEncoding(declEnc) {
				kind = xmlLatin1
			}
		}
	}

	s := &xmlScanner{}
	switch kind {
	case xmlUTF16LE, xmlUTF16BE:
		if len(body)%2 == 1 {
			// UTF16Reader 读到奇数个字节会抛 CharConversionException（Tika 随后把数据截半重试）
			return xmlName{}, errMalformedXML
		}
		u := make([]uint16, 0, len(body)/2)
		for i := 0; i+1 < len(body); i += 2 {
			if kind == xmlUTF16LE {
				u = append(u, uint16(body[i])|uint16(body[i+1])<<8)
			} else {
				u = append(u, uint16(body[i])<<8|uint16(body[i+1]))
			}
		}
		for i := 0; i < len(u); i++ {
			c := u[i]
			switch {
			case c >= 0xD800 && c < 0xDC00 && i+1 < len(u) && u[i+1] >= 0xDC00 && u[i+1] < 0xE000:
				s.r = append(s.r, utf16.DecodeRune(rune(c), rune(u[i+1])))
				i++
			case c >= 0xD800 && c < 0xE000:
				// 孤立的代理项：UTF16Reader 抛 CharConversionException，与 UTF-8 的惰性规则一致
				if len(s.r) < 5 {
					return xmlName{}, errMalformedXML
				}
				s.badTail = true
				i = len(u)
			default:
				s.r = append(s.r, rune(c))
			}
		}
	case xmlLatin1:
		if isXMLMultiByteEncoding(declEnc) {
			s.r = decodeXMLMultiByte(body, declEnc)
			break
		}
		s.r = make([]rune, len(body))
		for i, b := range body {
			s.r[i] = rune(b)
		}
	default:
		lenient := declEnc != "" && declEnc != "utf-8"
		s.r = make([]rune, 0, len(body))
		for i := 0; i < len(body); {
			r, size := utf8.DecodeRune(body[i:])
			if r == utf8.RuneError && size <= 1 {
				if lenient {
					// 声明的编码不是严格的 "UTF-8"（例如 utf8）时 Xerces 用 InputStreamReader，非法字节变成 U+FFFD
					s.r = append(s.r, utf8.RuneError)
					i++
					continue
				}
				// 解码是惰性的：非法字节之前的内容照常解析，只有解析推进到这里才抛 CharConversionException；
				// 但前 4 个字符是编码探测时一次读完的，非法字节落在其中（含紧跟其后的第 5 个字符位置）会立即失败
				if len(s.r) < 5 {
					return xmlName{}, errMalformedXML
				}
				s.badTail = true
				break
			}
			s.r = append(s.r, r)
			i += size
		}
	}
	s.kind = kind
	return s.parse()
}

// xmlScanner 在解码后的字符序列上解析序言与根元素的起始标签。
type xmlScanner struct {
	r          []rune
	pos        int
	kind       xmlEncodingKind
	badTail    bool // 序列之后还有非法字节：读到末尾说明解析器会撞上字符转换错误
	hasDoctype bool
	// externalDTD 为真时（DOCTYPE 带 SYSTEM 或 PUBLIC），解析器不会因未声明的实体报致命错误
	externalDTD bool
	// entities 记录内部子集声明的通用实体：true 表示可以出现在属性值里（内部实体且不含 `<`），
	// false 表示外部或含 `<`，引用它是致命错误
	entities map[string]bool
	// peValues 记录声明过的参数实体的替换文本
	peValues map[string]string
	// version11 为真时按 XML 1.1 处理：允许 `xmlns:p=""`，不接受以冒号开头的元素名
	version11 bool
	// standalone 为真（`standalone="yes"`）时，即使有外部子集，未声明的实体引用也是致命错误
	standalone bool
}

func (s *xmlScanner) fail() error {
	if s.pos >= len(s.r) && s.badTail {
		return errMalformedXML
	}
	return errXMLFatal
}

func (s *xmlScanner) at(offset int) rune {
	if s.pos+offset < len(s.r) {
		return s.r[s.pos+offset]
	}
	return -1
}

func (s *xmlScanner) hasPrefix(p string) bool {
	for i, c := range p {
		if s.at(i) != c {
			return false
		}
	}
	return true
}

func isXMLSpace(r rune) bool { return r == ' ' || r == '\t' || r == '\r' || r == '\n' }

func isXMLChar(r rune) bool {
	return r == 0x9 || r == 0xA || r == 0xD || (r >= 0x20 && r <= 0xD7FF) || (r >= 0xE000 && r <= 0xFFFD) ||
		(r >= 0x10000 && r <= 0x10FFFF)
}

// xmlCharFlags 返回 XMLChar.CHARS 里 BMP 字符的标志位（xmlchar_table.go，由 JDK 的 XMLChar 机械转换）。
func xmlCharFlags(r rune) uint8 {
	if r < 0 || r > 0xFFFF {
		return 0
	}
	// 二分找到最后一个 start <= r 的游程
	lo, hi := 0, len(xmlCharRuns)-1
	for lo < hi {
		mid := (lo + hi + 1) / 2
		if rune(xmlCharRuns[mid].start) <= r {
			lo = mid
		} else {
			hi = mid - 1
		}
	}
	return xmlCharRuns[lo].flags
}

// isNameStart 判断名字的起始字符。XML 1.0 下 Xerces 用 XMLChar 的字符表（第 2 版的字母定义，Unicode 2.0 时代），
// 补充平面的字符不算；XML 1.1 下用第 5 版的区间表。
func (s *xmlScanner) isNameStart(r rune) bool {
	if !s.version11 {
		return xmlCharFlags(r)&xmlMaskNameStart != 0
	}
	return r == ':' || r == '_' || (r >= 'A' && r <= 'Z') || (r >= 'a' && r <= 'z') || (r >= 0xC0 && r <= 0xD6) ||
		(r >= 0xD8 && r <= 0xF6) || (r >= 0xF8 && r <= 0x2FF) || (r >= 0x370 && r <= 0x37D) || (r >= 0x37F && r <= 0x1FFF) ||
		(r >= 0x200C && r <= 0x200D) || (r >= 0x2070 && r <= 0x218F) || (r >= 0x2C00 && r <= 0x2FEF) ||
		(r >= 0x3001 && r <= 0xD7FF) || (r >= 0xF900 && r <= 0xFDCF) || (r >= 0xFDF0 && r <= 0xFFFD) ||
		(r >= 0x10000 && r <= 0xEFFFF)
}

func (s *xmlScanner) isNameChar(r rune) bool {
	if !s.version11 {
		return xmlCharFlags(r)&xmlMaskName != 0
	}
	return s.isNameStart(r) || r == '-' || r == '.' || (r >= '0' && r <= '9') || r == 0xB7 ||
		(r >= 0x300 && r <= 0x36F) || (r >= 0x203F && r <= 0x2040)
}

func (s *xmlScanner) skipSpace() int {
	n := 0
	for s.pos < len(s.r) && isXMLSpace(s.r[s.pos]) {
		s.pos++
		n++
	}
	return n
}

func (s *xmlScanner) parseName() string {
	start := s.pos
	if s.pos >= len(s.r) || !s.isNameStart(s.r[s.pos]) {
		return ""
	}
	for s.pos < len(s.r) && s.isNameChar(s.r[s.pos]) {
		s.pos++
	}
	return string(s.r[start:s.pos])
}

// quoted 读取带引号的字面量，返回内容；内容里不能有同种引号。
func (s *xmlScanner) quoted() (string, bool) {
	q := s.at(0)
	if q != '"' && q != '\'' {
		return "", false
	}
	s.pos++
	start := s.pos
	for s.pos < len(s.r) {
		c := s.r[s.pos]
		if c == q {
			v := string(s.r[start:s.pos])
			s.pos++
			return v, true
		}
		if !isXMLChar(c) {
			return "", false
		}
		s.pos++
	}
	return "", false
}

// quotedPubid 读取 PUBLIC 标识符的第一个字面量：只允许 PubidChar（XMLChar 的 MASK_PUBID）。
func (s *xmlScanner) quotedPubid() bool {
	q := s.at(0)
	if q != '"' && q != '\'' {
		return false
	}
	s.pos++
	for s.pos < len(s.r) {
		c := s.r[s.pos]
		if c == q {
			s.pos++
			return true
		}
		if xmlCharFlags(c)&xmlMaskPubID == 0 {
			return false
		}
		s.pos++
	}
	return false
}

func (s *xmlScanner) expect(c rune) bool {
	if s.at(0) == c {
		s.pos++
		return true
	}
	return false
}

func (s *xmlScanner) parse() (xmlName, error) {
	root, err := s.parseDocument()
	if err != nil && s.badTail && s.pos >= len(s.r) {
		// 解析在非法字节处被迫停下：Tika 把数据截半后重试
		err = errMalformedXML
	}
	return root, err
}

func (s *xmlScanner) parseDocument() (xmlName, error) {
	if s.hasPrefix("<?xml") && isXMLSpace(s.at(5)) {
		if err := s.parseXMLDecl(); err != nil {
			return xmlName{}, err
		}
	}
	for {
		s.skipSpace()
		switch {
		case s.pos >= len(s.r):
			return xmlName{}, s.fail()
		case s.hasPrefix("<?"):
			if err := s.parsePI(); err != nil {
				return xmlName{}, err
			}
		case s.hasPrefix("<!--"):
			if err := s.parseComment(); err != nil {
				return xmlName{}, err
			}
		case s.hasPrefix("<!DOCTYPE") && !s.hasDoctype:
			if err := s.parseDoctype(); err != nil {
				return xmlName{}, err
			}
		case s.at(0) == '<' && s.isNameStart(s.at(1)):
			return s.parseStartTag()
		default:
			return xmlName{}, s.fail()
		}
	}
}

func (s *xmlScanner) parseXMLDecl() error {
	s.pos += 5
	s.skipSpace()
	if !s.hasPrefix("version") {
		return errXMLFatal
	}
	s.pos += 7
	s.skipSpace()
	if !s.expect('=') {
		return errXMLFatal
	}
	s.skipSpace()
	version, ok := s.quoted()
	if !ok || (version != "1.0" && version != "1.1") {
		return errXMLFatal
	}
	s.version11 = version == "1.1"
	sawSpace := s.skipSpace() > 0
	if sawSpace && s.hasPrefix("encoding") {
		s.pos += 8
		s.skipSpace()
		if !s.expect('=') {
			return errXMLFatal
		}
		s.skipSpace()
		enc, ok := s.quoted()
		if !ok || enc == "" || !validXMLEncodingName(enc) {
			return errXMLFatal
		}
		if err := s.checkEncoding(strings.ToLower(enc)); err != nil {
			return err
		}
		sawSpace = s.skipSpace() > 0
	}
	if sawSpace && s.hasPrefix("standalone") {
		s.pos += 10
		s.skipSpace()
		if !s.expect('=') {
			return errXMLFatal
		}
		s.skipSpace()
		v, ok := s.quoted()
		if !ok || (v != "yes" && v != "no") {
			return errXMLFatal
		}
		s.standalone = v == "yes"
		s.skipSpace()
	}
	if !s.hasPrefix("?>") {
		return errXMLFatal
	}
	s.pos += 2
	return nil
}

func validXMLEncodingName(enc string) bool {
	for i, c := range enc {
		letter := (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z')
		if i == 0 && !letter {
			return false
		}
		if !letter && !(c >= '0' && c <= '9') && c != '.' && c != '_' && c != '-' {
			return false
		}
	}
	return true
}

// checkEncoding 校验 encoding 声明与实际探测到的字节序是否相容。
func (s *xmlScanner) checkEncoding(enc string) error {
	switch s.kind {
	case xmlUTF16LE, xmlUTF16BE:
		if enc == "utf-16" || enc == "utf-16le" || enc == "utf-16be" || enc == "iso-10646-ucs-2" || enc == "ucs-2" {
			return nil
		}
		return errXMLFatal
	case xmlLatin1:
		return nil
	}
	if enc == "utf-8" || enc == "utf8" {
		return nil
	}
	return errXMLFatal
}

func (s *xmlScanner) parsePI() error {
	s.pos += 2
	target := s.parseName()
	if target == "" || strings.EqualFold(target, "xml") {
		return errXMLFatal
	}
	if s.hasPrefix("?>") {
		s.pos += 2
		return nil
	}
	if s.skipSpace() == 0 {
		return errXMLFatal
	}
	for s.pos < len(s.r) {
		if s.hasPrefix("?>") {
			s.pos += 2
			return nil
		}
		if !isXMLChar(s.r[s.pos]) {
			return errXMLFatal
		}
		s.pos++
	}
	return s.fail()
}

func (s *xmlScanner) parseComment() error {
	s.pos += 4
	for s.pos < len(s.r) {
		c := s.r[s.pos]
		if c == '-' && s.at(1) == '-' {
			if s.at(2) == '>' {
				s.pos += 3
				return nil
			}
			return errXMLFatal
		}
		if !isXMLChar(c) {
			return errXMLFatal
		}
		s.pos++
	}
	return s.fail()
}

func (s *xmlScanner) parseDoctype() error {
	s.pos += 9
	if s.skipSpace() == 0 || s.parseName() == "" {
		return errXMLFatal
	}
	s.hasDoctype = true
	s.skipSpace()
	switch {
	case s.hasPrefix("SYSTEM"):
		s.externalDTD = true
		s.pos += 6
		if s.skipSpace() == 0 {
			return errXMLFatal
		}
		if _, ok := s.quoted(); !ok {
			return errXMLFatal
		}
	case s.hasPrefix("PUBLIC"):
		s.externalDTD = true
		s.pos += 6
		if s.skipSpace() == 0 {
			return errXMLFatal
		}
		if !s.quotedPubid() {
			return errXMLFatal
		}
		if s.skipSpace() == 0 {
			return errXMLFatal
		}
		if _, ok := s.quoted(); !ok {
			return errXMLFatal
		}
	}
	s.skipSpace()
	if s.at(0) == '[' {
		s.pos++
		if err := s.skipInternalSubset(); err != nil {
			return err
		}
		s.skipSpace()
	}
	if !s.expect('>') {
		return s.fail()
	}
	return nil
}

// skipInternalSubset 解析 DOCTYPE 的内部子集：只接受空白、参数实体引用、注释、处理指令和四种标记声明，
// 其它内容（例如游离的引号）是致命错误；同时记录声明过的通用实体名，供属性值里的 `&name;` 校验。
func (s *xmlScanner) skipInternalSubset() error {
	for s.pos < len(s.r) {
		s.skipSpace()
		switch {
		case s.at(0) == ']':
			s.pos++
			return nil
		case s.at(0) == '%':
			s.pos++
			name := s.parseName()
			if name == "" || !s.expect(';') {
				return errXMLFatal
			}
			// 参数实体的替换文本必须本身是合法的标记声明（这里只认空串或以 `<` 开头），否则是致命错误
			if v, ok := s.peValues[name]; !ok || (strings.TrimSpace(v) != "" && !strings.HasPrefix(strings.TrimSpace(v), "<")) {
				return errXMLFatal
			}
		case s.hasPrefix("<!--"):
			if err := s.parseComment(); err != nil {
				return err
			}
		case s.hasPrefix("<?"):
			if err := s.parsePI(); err != nil {
				return err
			}
		case s.hasPrefix("<!ENTITY"):
			if err := s.parseEntityDecl(); err != nil {
				return err
			}
		case s.hasPrefix("<!ELEMENT"), s.hasPrefix("<!ATTLIST"), s.hasPrefix("<!NOTATION"):
			s.pos += 2
			if err := s.skipDeclaration(); err != nil {
				return err
			}
		default:
			return s.fail()
		}
	}
	return s.fail()
}

// parseEntityDecl 解析 `<!ENTITY ...>`，记录实体名与是否可以出现在属性值里。
func (s *xmlScanner) parseEntityDecl() error {
	s.pos += 8
	if s.skipSpace() == 0 {
		return errXMLFatal
	}
	parameter := s.expect('%')
	if parameter && s.skipSpace() == 0 {
		return errXMLFatal
	}
	name := s.parseName()
	if name == "" || s.skipSpace() == 0 {
		return errXMLFatal
	}
	value, external := "", true
	if c := s.at(0); c == '"' || c == '\'' {
		v, ok := s.quoted()
		if !ok {
			return errXMLFatal
		}
		value, external = v, false
	}
	if parameter {
		if s.peValues == nil {
			s.peValues = map[string]string{}
		}
		s.peValues[name] = value
	} else {
		if s.entities == nil {
			s.entities = map[string]bool{}
		}
		if _, seen := s.entities[name]; !seen {
			s.entities[name] = !external && !strings.Contains(value, "<")
		}
	}
	return s.skipDeclaration()
}

// skipDeclaration 跳到标记声明结尾的 `>`，引号里的 `>` 不算。
func (s *xmlScanner) skipDeclaration() error {
	for s.pos < len(s.r) {
		c := s.r[s.pos]
		switch {
		case c == '>':
			s.pos++
			return nil
		case c == '"' || c == '\'':
			s.pos++
			for s.pos < len(s.r) && s.r[s.pos] != c {
				s.pos++
			}
			if s.pos >= len(s.r) {
				return s.fail()
			}
			s.pos++
		default:
			if !isXMLChar(c) {
				return errXMLFatal
			}
			s.pos++
		}
	}
	return s.fail()
}

type xmlAttr struct {
	prefix, local, value string
}

func (s *xmlScanner) parseStartTag() (xmlName, error) {
	s.pos++ // <
	qname := s.parseName()
	var attrs []xmlAttr
	seen := map[string]bool{}
	for {
		hadSpace := s.skipSpace() > 0
		if s.pos >= len(s.r) {
			return xmlName{}, s.fail()
		}
		if s.at(0) == '>' {
			s.pos++
			break
		}
		if s.at(0) == '/' && s.at(1) == '>' {
			s.pos += 2
			break
		}
		if !hadSpace {
			return xmlName{}, errXMLFatal
		}
		an := s.parseName()
		if an == "" {
			return xmlName{}, errXMLFatal
		}
		s.skipSpace()
		if !s.expect('=') {
			return xmlName{}, s.fail()
		}
		s.skipSpace()
		value, err := s.attrValue()
		if err != nil {
			return xmlName{}, err
		}
		if seen[an] {
			return xmlName{}, errXMLFatal
		}
		seen[an] = true
		prefix, local, ok := s.splitQName(an)
		if !ok {
			return xmlName{}, errXMLFatal
		}
		attrs = append(attrs, xmlAttr{prefix: prefix, local: local, value: value})
	}

	const xmlNS = "http://www.w3.org/XML/1998/namespace"
	const xmlnsNS = "http://www.w3.org/2000/xmlns/"
	bindings := map[string]string{"xml": xmlNS}
	defaultNS := ""
	for _, a := range attrs {
		switch {
		case a.prefix == "" && a.local == "xmlns":
			if a.value == xmlNS || a.value == xmlnsNS {
				return xmlName{}, errXMLFatal
			}
			defaultNS = a.value
		case a.prefix == "xmlns":
			if a.local == "xmlns" || (a.value == "" && !s.version11) || a.value == xmlnsNS || (a.local == "xml") != (a.value == xmlNS) {
				return xmlName{}, errXMLFatal
			}
			if a.value == "" {
				// XML 1.1：取消前缀绑定
				delete(bindings, a.local)
			} else {
				bindings[a.local] = a.value
			}
		}
	}
	// 带前缀的属性必须绑定；展开后同名的属性视为重复
	expanded := map[xmlName]bool{}
	for _, a := range attrs {
		if a.prefix == "" {
			if a.local == "xmlns" {
				continue
			}
			key := xmlName{local: a.local}
			if expanded[key] {
				return xmlName{}, errXMLFatal
			}
			expanded[key] = true
			continue
		}
		if a.prefix == "xmlns" {
			continue
		}
		uri, ok := bindings[a.prefix]
		if !ok {
			return xmlName{}, errXMLFatal
		}
		key := xmlName{ns: uri, local: a.local}
		if expanded[key] {
			return xmlName{}, errXMLFatal
		}
		expanded[key] = true
	}
	prefix, local, ok := s.splitQName(qname)
	if !ok {
		return xmlName{}, errXMLFatal
	}
	if prefix == "" {
		return xmlName{ns: defaultNS, local: local}, nil
	}
	uri, ok := bindings[prefix]
	if !ok {
		return xmlName{}, errXMLFatal
	}
	return xmlName{ns: uri, local: local}, nil
}

// splitQName 把 `prefix:local` 拆开；多个冒号、空前缀或空本地名都是命名空间错误。
func (s *xmlScanner) splitQName(q string) (prefix, local string, ok bool) {
	i := strings.IndexByte(q, ':')
	if i < 0 {
		return "", q, true
	}
	if i == 0 {
		// XML 1.0：Xerces 把以冒号开头的名字整体当作无前缀的本地名；XML 1.1 则报错
		return "", q, !s.version11
	}
	prefix, local = q[:i], q[i+1:]
	if prefix == "" || local == "" || strings.Contains(local, ":") {
		return "", "", false
	}
	return prefix, local, true
}

// attrValue 读取属性值：不允许 `<`，实体引用认预定义的五个、字符引用和内部子集声明过的实体；DOCTYPE 带外部子集时放过未声明的实体。
func (s *xmlScanner) attrValue() (string, error) {
	q := s.at(0)
	if q != '"' && q != '\'' {
		return "", s.fail()
	}
	s.pos++
	var b strings.Builder
	for s.pos < len(s.r) {
		c := s.r[s.pos]
		switch {
		case c == q:
			s.pos++
			return b.String(), nil
		case c == '<':
			return "", errXMLFatal
		case c == '&':
			r, err := s.reference()
			if err != nil {
				return "", err
			}
			b.WriteString(r)
		default:
			if !isXMLChar(c) {
				return "", errXMLFatal
			}
			b.WriteRune(c)
			s.pos++
		}
	}
	return "", s.fail()
}

func (s *xmlScanner) reference() (string, error) {
	s.pos++ // &
	if s.at(0) == '#' {
		s.pos++
		base := 10
		if s.at(0) == 'x' {
			base = 16
			s.pos++
		}
		v, digits := 0, 0
		for s.pos < len(s.r) {
			c := s.r[s.pos]
			d := -1
			switch {
			case c >= '0' && c <= '9':
				d = int(c - '0')
			case base == 16 && c >= 'a' && c <= 'f':
				d = int(c-'a') + 10
			case base == 16 && c >= 'A' && c <= 'F':
				d = int(c-'A') + 10
			}
			if d < 0 {
				break
			}
			v = v*base + d
			digits++
			s.pos++
			if v > 0x10FFFF {
				return "", errXMLFatal
			}
		}
		if digits == 0 || !s.expect(';') || !isXMLChar(rune(v)) {
			return "", errXMLFatal
		}
		return string(rune(v)), nil
	}
	name := s.parseName()
	if name == "" || !s.expect(';') {
		return "", errXMLFatal
	}
	switch name {
	case "lt":
		return "<", nil
	case "gt":
		return ">", nil
	case "amp":
		return "&", nil
	case "quot":
		return "\"", nil
	case "apos":
		return "'", nil
	}
	if ok, declared := s.entities[name]; declared {
		if !ok {
			return "", errXMLFatal
		}
		return "", nil
	}
	if s.externalDTD && !s.standalone {
		return "", nil
	}
	return "", errXMLFatal
}
