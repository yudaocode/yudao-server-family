package filetype

import (
	"errors"
	"fmt"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf8"
)

// 本文件把 tika-mimetypes.xml 里出现的 Java 正则翻译成 Go（RE2）语法。
// 只覆盖这份 XML 与 glob 编译会用到的构造：字符类、分组、量词、`(?s)` `(?i)`、`\xHH` `\uHHHH`、`\s` `\d` `\b`。
// 遇到 RE2 不支持的构造（反向引用、环视、占有量词）返回 errUnsupportedRegex，由调用方走手写的等价匹配。

var errUnsupportedRegex = errors.New("filetype: RE2 不支持的 Java 正则构造")

// goRepeatLimit 是 RE2 重复次数的上限，`{n,m}` 超过时要拆成多段。
const goRepeatLimit = 1000

// javaDotClass 是 Java 非 DOTALL 时 `.` 的含义：排除 \n、\r、\u0085 以及 U+2028、U+2029 五种行终止符。
const javaDotClass = `[^\n\r\x{85}\x{2028}\x{2029}]`

// javaNonWordOrEnd 是「下一个字符不是 Java 单词字符（字母、数字、下划线，Latin-1 范围含带音符的字母），或已到末尾」。
const javaNonWordOrEnd = `(?:\z|[^0-9A-Za-z_\x{AA}\x{B5}\x{BA}\x{C0}-\x{D6}\x{D8}-\x{F6}\x{F8}-\x{FF}])`

var javaRepeatPattern = regexp.MustCompile(`^\{(\d+)(,(\d*))?\}`)

// translateJavaRegex 把 Java 正则翻译为 Go 正则文本，语义保持一致（匹配与否）。
func translateJavaRegex(pattern string) (string, error) {
	rs := []rune(pattern)
	var out []byte
	dotAll := false
	inClass := false
	atomStart := -1
	var groups []int

	writeRune := func(r rune) {
		out = utf8.AppendRune(out, r)
	}
	// 读取 \x、\u 的十六进制转义，返回新下标
	hexEscape := func(i int, digits int) (string, int, error) {
		if i+digits >= len(rs) {
			return "", i, fmt.Errorf("filetype: 十六进制转义不完整: %q", pattern)
		}
		h := string(rs[i+1 : i+1+digits])
		if _, err := strconv.ParseUint(h, 16, 32); err != nil {
			return "", i, fmt.Errorf("filetype: 十六进制转义非法: %q", pattern)
		}
		return h, i + digits, nil
	}

	for i := 0; i < len(rs); i++ {
		c := rs[i]
		if inClass {
			switch c {
			case '\\':
				if i+1 >= len(rs) {
					return "", fmt.Errorf("filetype: 正则以反斜杠结尾: %q", pattern)
				}
				i++
				n := rs[i]
				switch {
				case n == 'x':
					h, ni, err := hexEscape(i, 2)
					if err != nil {
						return "", err
					}
					out = append(out, `\x`...)
					out = append(out, h...)
					i = ni
				case n == 'u':
					h, ni, err := hexEscape(i, 4)
					if err != nil {
						return "", err
					}
					out = append(out, `\x{`...)
					out = append(out, h...)
					out = append(out, '}')
					i = ni
				case n == 's':
					out = append(out, javaWhitespace...)
				case n == 'd' || n == 'D' || n == 'w' || n == 'W' || n == 'n' || n == 'r' || n == 't' || n == 'f':
					out = append(out, '\\')
					writeRune(n)
				case n < 0x80 && !isASCIILetterOrDigit(byte(n)):
					out = append(out, '\\')
					writeRune(n)
				default:
					return "", errUnsupportedRegex
				}
			case ']':
				inClass = false
				out = append(out, ']')
			case '[':
				return "", errUnsupportedRegex
			case '&':
				if i+1 < len(rs) && rs[i+1] == '&' {
					return "", errUnsupportedRegex
				}
				out = append(out, '&')
			default:
				writeRune(c)
			}
			continue
		}

		switch c {
		case '\\':
			if i+1 >= len(rs) {
				return "", fmt.Errorf("filetype: 正则以反斜杠结尾: %q", pattern)
			}
			i++
			n := rs[i]
			atomStart = len(out)
			switch {
			case n == 'x':
				h, ni, err := hexEscape(i, 2)
				if err != nil {
					return "", err
				}
				out = append(out, `\x`...)
				out = append(out, h...)
				i = ni
			case n == 'u':
				h, ni, err := hexEscape(i, 4)
				if err != nil {
					return "", err
				}
				out = append(out, `\x{`...)
				out = append(out, h...)
				out = append(out, '}')
				i = ni
			case n == 's':
				out = append(out, '[')
				out = append(out, javaWhitespace...)
				out = append(out, ']')
			case n == 'S':
				out = append(out, `[^`...)
				out = append(out, javaWhitespace...)
				out = append(out, ']')
			case n == 'b':
				// Java 的 \b 按 Character.isLetterOrDigit 判定单词字符（含 Latin-1 字母），RE2 的 \b 只认 ASCII。
				// 只支持出现在整条正则末尾、紧跟在 ASCII 单词字符之后的情形，此时等价于「后面不是单词字符或已到末尾」
				if i+1 != len(rs) || len(out) == 0 || !(isASCIILetterOrDigit(out[len(out)-1]) || out[len(out)-1] == '_') {
					return "", errUnsupportedRegex
				}
				out = append(out, javaNonWordOrEnd...)
			case n == 'A' || n == 'z' || n == 'd' || n == 'D' || n == 'w' || n == 'W' ||
				n == 'n' || n == 'r' || n == 't' || n == 'f':
				out = append(out, '\\')
				writeRune(n)
			case n < 0x80 && !isASCIILetterOrDigit(byte(n)):
				out = append(out, '\\')
				writeRune(n)
			default:
				// 反向引用 \1、\Z、\p{..}、\Q..\E 等
				return "", errUnsupportedRegex
			}
		case '(':
			if i+1 < len(rs) && rs[i+1] == '?' {
				// 只支持 (?:...) 与 (?flags)
				rest := string(rs[i+2:])
				switch {
				case strings.HasPrefix(rest, ":"):
					groups = append(groups, len(out))
					out = append(out, `(?:`...)
					i += 2
				default:
					end := strings.IndexByte(rest, ')')
					if end <= 0 || strings.Trim(rest[:end], "is") != "" {
						return "", errUnsupportedRegex
					}
					if strings.Contains(rest[:end], "s") {
						dotAll = true
					}
					out = append(out, "(?"...)
					out = append(out, rest[:end]...)
					out = append(out, ')')
					i += 2 + utf8.RuneCountInString(rest[:end])
				}
			} else {
				groups = append(groups, len(out))
				out = append(out, '(')
			}
		case ')':
			if len(groups) == 0 {
				return "", fmt.Errorf("filetype: 正则括号不匹配: %q", pattern)
			}
			atomStart = groups[len(groups)-1]
			groups = groups[:len(groups)-1]
			out = append(out, ')')
		case '*', '+', '?':
			out = append(out, byte(c))
			if i+1 < len(rs) {
				if rs[i+1] == '?' {
					out = append(out, '?')
					i++
				} else if rs[i+1] == '+' {
					return "", errUnsupportedRegex
				}
			}
		case '{':
			m := javaRepeatPattern.FindStringSubmatch(string(rs[i:]))
			if m == nil || atomStart < 0 {
				return "", fmt.Errorf("filetype: 正则量词非法: %q", pattern)
			}
			lo, _ := strconv.Atoi(m[1])
			hi := lo
			open := false
			if m[2] != "" {
				if m[3] == "" {
					open = true
				} else {
					hi, _ = strconv.Atoi(m[3])
				}
			}
			i += utf8.RuneCountInString(m[0]) - 1
			lazy := false
			if i+1 < len(rs) {
				if rs[i+1] == '?' {
					lazy = true
					i++
				} else if rs[i+1] == '+' {
					return "", errUnsupportedRegex
				}
			}
			atom := string(out[atomStart:])
			out = out[:atomStart]
			expanded, err := expandRepeat(atom, lo, hi, m[2] != "", open, lazy)
			if err != nil {
				return "", err
			}
			out = append(out, expanded...)
		case '[':
			atomStart = len(out)
			inClass = true
			out = append(out, '[')
			if i+1 < len(rs) && rs[i+1] == '^' {
				out = append(out, '^')
				i++
			}
		case '.':
			atomStart = len(out)
			if dotAll {
				out = append(out, '.')
			} else {
				out = append(out, javaDotClass...)
			}
		case '|', '^', '$':
			out = append(out, byte(c))
		default:
			atomStart = len(out)
			writeRune(c)
		}
	}
	if inClass || len(groups) != 0 {
		return "", fmt.Errorf("filetype: 正则括号不匹配: %q", pattern)
	}
	return string(out), nil
}

func isASCIILetterOrDigit(b byte) bool {
	return ('0' <= b && b <= '9') || ('a' <= b && b <= 'z') || ('A' <= b && b <= 'Z')
}

// expandRepeat 把 atom{lo,hi} 展开成 RE2 能接受的写法：重复次数超过 1000 时拆成多段。
func expandRepeat(atom string, lo, hi int, hasComma, open, lazy bool) (string, error) {
	suffix := ""
	if lazy {
		suffix = "?"
	}
	switch {
	case !hasComma:
		var b strings.Builder
		for lo > goRepeatLimit {
			b.WriteString(atom + "{" + strconv.Itoa(goRepeatLimit) + "}")
			lo -= goRepeatLimit
		}
		b.WriteString(atom + "{" + strconv.Itoa(lo) + "}")
		return b.String(), nil
	case open:
		if lo > goRepeatLimit {
			return "", errUnsupportedRegex
		}
		return atom + "{" + strconv.Itoa(lo) + ",}" + suffix, nil
	default:
		if lo > goRepeatLimit || hi < lo {
			return "", errUnsupportedRegex
		}
		if hi <= goRepeatLimit {
			return atom + "{" + strconv.Itoa(lo) + "," + strconv.Itoa(hi) + "}" + suffix, nil
		}
		var b strings.Builder
		b.WriteString(atom + "{" + strconv.Itoa(lo) + "," + strconv.Itoa(goRepeatLimit) + "}" + suffix)
		rest := hi - goRepeatLimit
		for rest > 0 {
			step := rest
			if step > goRepeatLimit {
				step = goRepeatLimit
			}
			b.WriteString(atom + "{0," + strconv.Itoa(step) + "}" + suffix)
			rest -= step
		}
		return b.String(), nil
	}
}

// compileJavaRegex 编译 Java 正则。anchoredEnd 为 true 时对应 String.matches（整串匹配），
// 否则对应 Matcher.lookingAt（从起点开始匹配，不要求匹配到末尾）。
func compileJavaRegex(pattern string, anchoredEnd bool) (*regexp.Regexp, error) {
	t, err := translateJavaRegex(pattern)
	if err != nil {
		return nil, err
	}
	expr := `\A(?:` + t + `)`
	if anchoredEnd {
		expr += `\z`
	}
	return regexp.Compile(expr)
}
