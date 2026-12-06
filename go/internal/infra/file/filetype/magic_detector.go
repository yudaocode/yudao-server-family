package filetype

import (
	"errors"
	"fmt"
	"regexp"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf16"
	"unicode/utf8"
)

// regexMagicLength 对应 MagicDetector 里正则类型固定读取的窗口大小（8KB）。
const regexMagicLength = 8 * 1024

// magicDetector 对应 Tika 的 MagicDetector：在字节流的偏移区间里查找固定字节、带掩码的字节或正则。
type magicDetector struct {
	typ           *mediaType
	length        int
	pattern       []byte
	patternLength int
	isRegex       bool
	ignoreCase    bool
	mask          []byte
	offsetBegin   int
	offsetEnd     int
	// regex 与 special 二选一：special 是 RE2 无法表达（反向引用、环视）的两条规则的手写等价实现。
	regex   *regexp.Regexp
	special func(region []byte) bool
}

// newMagicDetector 对应 MagicDetector 构造器：pattern 先按 mask 取位，长度取 pattern 与 mask 的较大者。
func newMagicDetector(t *mediaType, pattern, mask []byte, isRegex, ignoreCase bool, begin, end int) (*magicDetector, error) {
	if t == nil {
		return nil, errors.New("filetype: Matching media type is null")
	}
	if pattern == nil {
		return nil, errors.New("filetype: Magic match pattern is null")
	}
	if begin < 0 || end < begin {
		return nil, fmt.Errorf("filetype: Invalid offset range: [%d,%d]", begin, end)
	}
	d := &magicDetector{typ: t, isRegex: isRegex, ignoreCase: ignoreCase, offsetBegin: begin, offsetEnd: end}
	d.patternLength = len(pattern)
	if len(mask) > d.patternLength {
		d.patternLength = len(mask)
	}
	if isRegex {
		d.length = regexMagicLength
	} else {
		d.length = d.patternLength
	}
	d.mask = make([]byte, d.patternLength)
	d.pattern = make([]byte, d.patternLength)
	for i := 0; i < d.patternLength; i++ {
		if i < len(mask) {
			d.mask[i] = mask[i]
		} else {
			d.mask[i] = 0xFF
		}
		if i < len(pattern) {
			d.pattern[i] = pattern[i] & d.mask[i]
		}
	}
	if isRegex {
		if err := d.compileRegex(); err != nil {
			return nil, err
		}
	}
	return d, nil
}

func (d *magicDetector) compileRegex() error {
	// Java 里是 new String(pattern, UTF_8)；非法字节按替换字符处理，Go 的字符串转 rune 行为一致
	text := string(d.pattern)
	re, err := compileJavaRegex(text, false)
	if d.ignoreCase && err == nil {
		re, err = compileJavaRegex("(?i)"+text, false)
	}
	if err == nil {
		d.regex = re
		return nil
	}
	if !errors.Is(err, errUnsupportedRegex) {
		return err
	}
	switch {
	case strings.Contains(text, `.{43}\1`):
		d.special = matchMSOwner
	case strings.Contains(text, `(?<=[\x00][^\x00]{0,10})`):
		d.special = matchDBF
	default:
		return fmt.Errorf("filetype: 无法翻译的正则 %q", text)
	}
	return nil
}

// matchMSOwner 是 application/x-ms-owner 的正则
// `(?s)^([\x05-\x0F])[\x00\x20-\x7E]{10}.{43}\1\x00` 的手写等价（含反向引用）。
func matchMSOwner(b []byte) bool {
	if len(b) < 56 || b[0] < 0x05 || b[0] > 0x0F {
		return false
	}
	for k := 1; k <= 10; k++ {
		if b[k] != 0 && (b[k] < 0x20 || b[k] > 0x7E) {
			return false
		}
	}
	return b[54] == b[0] && b[55] == 0
}

// matchDBF 是 application/x-dbf 的正则（含 `(?<=[\x00][^\x00]{0,10})` 环视）的手写等价：
// 首字节取自固定集合，第 3、4 字节在给定范围，偏移 8-11 处的两组二选一，偏移 43 前的最近一个 0 与它之间
// 不超过 10 个非 0 字节，偏移 43 处是 A-Z、@ 或 +。
func matchDBF(b []byte) bool {
	if len(b) < 44 {
		return false
	}
	switch b[0] {
	case 0x02, 0x03, 0x30, 0x31, 0x32, 0x43, 0x63, 0x83, 0x8B, 0xCB, 0xF5, 0xE5, 0xFB:
	default:
		return false
	}
	if b[2] < 0x01 || b[2] > 0x0C || b[3] < 0x01 || b[3] > 0x1F {
		return false
	}
	if !(b[9] != 0 || b[8] >= 0x41) {
		return false
	}
	if !((b[10] != 0 && b[10] != 1) || b[11] != 0) {
		return false
	}
	run := 0
	for 42-run >= 0 && b[42-run] != 0 {
		run++
	}
	if run > 10 || 42-run < 0 {
		return false
	}
	c := b[43]
	return (c >= 'A' && c <= 'Z') || c == '@' || c == '+'
}

// parseMagicDetector 对应 MagicDetector.parse：offset 形如 `0` 或 `0:8192`，value 与 mask 按 type 解码。
func parseMagicDetector(t *mediaType, kind string, offset, value, mask *string) (*magicDetector, error) {
	start, end := 0, 0
	if offset != nil {
		if colon := strings.IndexByte(*offset, ':'); colon == -1 {
			v, err := strconv.ParseInt(*offset, 10, 32)
			if err != nil {
				return nil, err
			}
			start, end = int(v), int(v)
		} else {
			a, err := strconv.ParseInt((*offset)[:colon], 10, 32)
			if err != nil {
				return nil, err
			}
			b, err := strconv.ParseInt((*offset)[colon+1:], 10, 32)
			if err != nil {
				return nil, err
			}
			start, end = int(a), int(b)
		}
	}
	pattern, err := decodeMagicValue(value, kind)
	if err != nil {
		return nil, err
	}
	var maskBytes []byte
	if mask != nil {
		if maskBytes, err = decodeMagicValue(mask, kind); err != nil {
			return nil, err
		}
	}
	return newMagicDetector(t, pattern, maskBytes, kind == "regex", kind == "stringignorecase", start, end)
}

// decodeMagicValue 对应 MagicDetector.decodeValue：按类型把 XML 里的文本值解码成字节。
// 值或类型缺失时返回 nil（由构造器报错）。
func decodeMagicValue(value *string, kind string) ([]byte, error) {
	if value == nil {
		return nil, nil
	}
	v := *value
	tmp, radix := v, 8
	if strings.HasPrefix(v, "0x") {
		tmp, radix = v[2:], 16
	}
	switch kind {
	case "string", "regex", "unicodeLE", "unicodeBE":
		return decodeMagicString(v, kind)
	case "stringignorecase":
		return decodeMagicString(strings.ToLower(v), kind)
	case "byte":
		return []byte(tmp), nil
	case "host16", "little16":
		i, err := strconv.ParseInt(tmp, radix, 32)
		if err != nil {
			return nil, err
		}
		return []byte{byte(i & 0xFF), byte(i >> 8)}, nil
	case "big16":
		i, err := strconv.ParseInt(tmp, radix, 32)
		if err != nil {
			return nil, err
		}
		return []byte{byte(i >> 8), byte(i & 0xFF)}, nil
	case "host32", "little32":
		i, err := strconv.ParseInt(tmp, radix, 64)
		if err != nil {
			return nil, err
		}
		return []byte{byte(i), byte(i >> 8), byte(i >> 16), byte(i >> 24)}, nil
	case "big32":
		i, err := strconv.ParseInt(tmp, radix, 64)
		if err != nil {
			return nil, err
		}
		return []byte{byte(i >> 24), byte(i >> 16), byte(i >> 8), byte(i)}, nil
	}
	return nil, nil
}

// decodeMagicString 对应 MagicDetector.decodeString：支持 `0x` 十六进制串，以及 `\\`、`\xHH`、`\r`、`\n`
// 和八进制转义；其它反斜杠序列按 Java 原实现处理（例如 `\t` 会得到一个 0 字节再接字母 t）。
func decodeMagicString(value, kind string) ([]byte, error) {
	if strings.HasPrefix(value, "0x") {
		vals := make([]byte, (len(value)-2)/2)
		for i := range vals {
			n, err := strconv.ParseInt(value[2+i*2:4+i*2], 16, 32)
			if err != nil {
				return nil, err
			}
			vals[i] = byte(n)
		}
		return vals, nil
	}
	u := utf16.Encode([]rune(value))
	var chars []uint16
	for i := 0; i < len(u); i++ {
		if u[i] != '\\' {
			chars = append(chars, u[i])
			continue
		}
		if i+1 >= len(u) {
			return nil, errors.New("filetype: magic 值以反斜杠结尾")
		}
		switch u[i+1] {
		case '\\':
			chars = append(chars, '\\')
			i++
		case 'x':
			if i+4 > len(u) {
				return nil, errors.New("filetype: magic 值的 \\x 转义不完整")
			}
			n, err := strconv.ParseInt(string(utf16.Decode(u[i+2:i+4])), 16, 32)
			if err != nil {
				return nil, err
			}
			chars = append(chars, uint16(n))
			i += 3
		case 'r':
			chars = append(chars, '\r')
			i++
		case 'n':
			chars = append(chars, '\n')
			i++
		default:
			j := i + 1
			for j < i+4 && j < len(u) && isJavaDigit(u[j]) {
				j++
			}
			// Short.decode("0" + digits)：八进制，取低 8 位；出现 8、9 时 Java 抛 NumberFormatException
			n, err := strconv.ParseInt("0"+string(utf16.Decode(u[i+1:j])), 8, 32)
			if err != nil {
				return nil, err
			}
			chars = append(chars, uint16(int8(n)))
			i = j - 1
		}
	}
	switch kind {
	case "unicodeLE":
		b := make([]byte, len(chars)*2)
		for i, c := range chars {
			b[i*2] = byte(c)
			b[i*2+1] = byte(c >> 8)
		}
		return b, nil
	case "unicodeBE":
		b := make([]byte, len(chars)*2)
		for i, c := range chars {
			b[i*2] = byte(c >> 8)
			b[i*2+1] = byte(c)
		}
		return b, nil
	}
	b := make([]byte, len(chars))
	for i, c := range chars {
		b[i] = byte(c)
	}
	return b, nil
}

func isJavaDigit(c uint16) bool { return unicode.IsDigit(rune(c)) }

func (d *magicDetector) getLength() int { return d.patternLength }

// matches 对应 MagicDetector.detect 返回非 octet-stream：data 是 magic 头部（最多 64KB）。
// 与 Java 一样，缓冲区按「窗口 + 偏移区间」分配并以 0 补齐，正则会在补齐的 0 上继续匹配。
func (d *magicDetector) matches(data []byte) bool {
	if len(data) < d.offsetBegin {
		return false
	}
	buf := make([]byte, d.length+(d.offsetEnd-d.offsetBegin))
	read := copy(buf, data[d.offsetBegin:])
	if d.isRegex {
		return d.matchRegex(buf)
	}
	if read < d.length {
		return false
	}
	for i := 0; i <= d.offsetEnd-d.offsetBegin; i++ {
		match := true
		for j := 0; match && j < d.length; j++ {
			masked := int(int8(buf[i+j])) & int(int8(d.mask[j]))
			if d.ignoreCase && masked >= 'A' && masked <= 'Z' {
				masked += 'a' - 'A'
			}
			match = masked == int(int8(d.pattern[j]))
		}
		if match {
			return true
		}
	}
	return false
}

// matchRegex 对应 Java 的 ISO_8859_1 解码加 region(i, length+i).lookingAt()：每个字节当作一个 Latin-1 字符。
func (d *magicDetector) matchRegex(buf []byte) bool {
	span := d.offsetEnd - d.offsetBegin
	if d.special != nil {
		for i := 0; i <= span; i++ {
			if d.special(buf[i : i+d.length]) {
				return true
			}
		}
		return false
	}
	text, offs := latin1Text(buf)
	for i := 0; i <= span; i++ {
		var sub string
		if offs == nil {
			sub = text[i : i+d.length]
		} else {
			sub = text[offs[i]:offs[i+d.length]]
		}
		if d.regex.MatchString(sub) {
			return true
		}
	}
	return false
}

// latin1Text 把字节按 Latin-1 转成 UTF-8 字符串；全是 ASCII 时 offs 为 nil（字节下标即字符下标），
// 否则 offs[i] 是第 i 个字符在结果里的字节偏移。
func latin1Text(buf []byte) (string, []int) {
	ascii := true
	for _, b := range buf {
		if b >= 0x80 {
			ascii = false
			break
		}
	}
	if ascii {
		return string(buf), nil
	}
	out := make([]byte, 0, len(buf)+len(buf)/2)
	offs := make([]int, len(buf)+1)
	for i, b := range buf {
		offs[i] = len(out)
		out = utf8.AppendRune(out, rune(b))
	}
	offs[len(buf)] = len(out)
	return string(out), offs
}
