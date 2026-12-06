package job

import (
	"unicode/utf16"
	"unicode/utf8"
)

// jstr 是 Java String 的 UTF-16 码元序列：Quartz 的解析按 char 下标取值、截取，越界时抛异常。
type jstr []uint16

// javaException Java 运行时异常（越界、NumberFormatException 等），在解析与计算的入口被恢复。
type javaException struct{ name string }

// parseError Quartz 的 ParseException。
type parseError struct{ msg string }

func (e parseError) Error() string { return e.msg }

func throwParse(msg string) {
	panic(parseError{msg: msg})
}

func throwJava(name string) {
	panic(javaException{name: name})
}

// javaUpperUS String#toUpperCase(Locale.US)：逐码点映射（表由 JDK 17 生成），其余码点不变；
// 无效的 UTF-8 字节按 U+FFFD。
func javaUpperUS(s string) jstr {
	out := make([]uint16, 0, len(s))
	for _, r := range s {
		if mapped, ok := javaUpperSpecial[r]; ok {
			for _, m := range mapped {
				out = utf16.AppendRune(out, m)
			}
			continue
		}
		if r == utf8.RuneError {
			out = append(out, 0xFFFD)
			continue
		}
		out = utf16.AppendRune(out, r)
	}
	return out
}

func (s jstr) charAt(i int) uint16 {
	if i < 0 || i >= len(s) {
		throwJava("StringIndexOutOfBoundsException")
	}
	return s[i]
}

func (s jstr) substring(begin, end int) jstr {
	if begin < 0 || end > len(s) || begin > end {
		throwJava("StringIndexOutOfBoundsException")
	}
	return s[begin:end]
}

func (s jstr) String() string {
	return string(utf16.Decode(s))
}

func (s jstr) equals(ascii string) bool {
	if len(s) != len(ascii) {
		return false
	}
	for i := range s {
		if s[i] != uint16(ascii[i]) {
			return false
		}
	}
	return true
}

func (s jstr) indexOf(c uint16, from int) int {
	if from < 0 {
		from = 0
	}
	for i := from; i < len(s); i++ {
		if s[i] == c {
			return i
		}
	}
	return -1
}

// trim String#trim：去掉首尾不大于 U+0020 的码元。
func (s jstr) trim() jstr {
	begin, end := 0, len(s)
	for begin < end && s[begin] <= ' ' {
		begin++
	}
	for end > begin && s[end-1] <= ' ' {
		end--
	}
	return s[begin:end]
}

// tokens StringTokenizer(s, delims)：按分隔码元切分，跳过空串。
func (s jstr) tokens(delims string) []jstr {
	isDelim := func(c uint16) bool {
		for i := 0; i < len(delims); i++ {
			if c == uint16(delims[i]) {
				return true
			}
		}
		return false
	}
	var out []jstr
	for i := 0; i < len(s); {
		for i < len(s) && isDelim(s[i]) {
			i++
		}
		start := i
		for i < len(s) && !isDelim(s[i]) {
			i++
		}
		if i > start {
			out = append(out, s[start:i])
		}
	}
	return out
}

// isLastDayToken s.matches("^L-[0-9]*[W]?")。
func (s jstr) isLastDayToken() bool {
	if len(s) < 2 || s[0] != 'L' || s[1] != '-' {
		return false
	}
	i := 2
	for i < len(s) && s[i] >= '0' && s[i] <= '9' {
		i++
	}
	if i < len(s) && s[i] == 'W' {
		i++
	}
	return i == len(s)
}

// javaParseInt Integer#parseInt(s)：可带一个正负号，数字按 Character#digit(char, 10)（含非 ASCII 的十进制数字），
// 超出 int 范围或格式不对时抛 NumberFormatException。
func javaParseInt(s jstr) int32 {
	const radix = 10
	if len(s) == 0 {
		throwJava("NumberFormatException")
	}
	negative := false
	i := 0
	limit := int64(-2147483647)
	if first := s[0]; first < '0' {
		switch first {
		case '-':
			negative = true
			limit = -2147483648
		case '+':
		default:
			throwJava("NumberFormatException")
		}
		if len(s) == 1 {
			throwJava("NumberFormatException")
		}
		i++
	}
	multmin := limit / radix
	var result int64
	for i < len(s) {
		digit, ok := javaDigits[s[i]]
		i++
		if !ok || result < multmin {
			throwJava("NumberFormatException")
		}
		result *= radix
		if result < limit+int64(digit) {
			throwJava("NumberFormatException")
		}
		result -= int64(digit)
	}
	if negative {
		return int32(result)
	}
	return int32(-result)
}

// valueOfChar String.valueOf(char)。
func valueOfChar(c uint16) jstr {
	return jstr{c}
}
