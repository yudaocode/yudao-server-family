// Package json 按 Java 侧的类型模型处理任意 JSON 值，对应 Jackson 2.21.4 把 JSON 读成 Map<String, Object>
// （UntypedObjectDeserializer）、yudao 的 ObjectMapper 再写回 JSON，以及这些对象的 Object#toString。
//
//   - 读取：对象是 LinkedHashMap（重复的键保留第一次出现的位置、取最后的值），数组是 ArrayList；整数按大小为 Integer、
//     Long 或 BigInteger（-0 为 0），带小数点或指数的为 Double（溢出为 ±Infinity）。
//   - 写出：Long 不在 (-2^53+1, 2^53-1) 开区间内时写成字符串（yudao NumberSerializer），Integer、BigInteger 照写数字；
//     Double 按 Java Double#toString，非有限值写成字符串（WRITE_NAN_AS_STRINGS）；字符串按 Jackson 的转义。
//   - toString：String 原样，数字与布尔按 Java 文本，Map 为 `{k=v, k2=v2}`，List 为 `[a, b]`，嵌套的 null 为 `null`。
package json

import (
	"bytes"
	stdjson "encoding/json"
	"errors"
	"fmt"
	"math"
	"math/big"
	"strconv"
	"strings"
)

// Kind 值的 Java 类型。
type Kind uint8

// 值的 Java 类型。
const (
	Null Kind = iota
	Bool
	String
	Int    // java.lang.Integer
	Long   // java.lang.Long
	BigInt // java.math.BigInteger
	Double // java.lang.Double
	Object // java.util.LinkedHashMap
	Array  // java.util.ArrayList
)

// Value 一个 JSON 值在 Java 侧的对象。零值是 null。
type Value struct {
	kind  Kind
	b     bool
	s     string // String 的内容、BigInt 的十进制文本
	i     int64
	f     float64
	keys  []string
	items []Value
}

// Kind 值的类型。
func (v Value) Kind() Kind { return v.kind }

// IsNull 是否为 null。
func (v Value) IsNull() bool { return v.kind == Null }

// Get 对象里键对应的值（Map#get）：不是对象或没有该键时返回 null。
func (v Value) Get(key string) Value {
	if v.kind != Object {
		return Value{}
	}
	for i, k := range v.keys {
		if k == key {
			return v.items[i]
		}
	}
	return Value{}
}

// StringOf Java String。
func StringOf(text string) Value { return Value{kind: String, s: text} }

// Text String 的内容；不是 String 时 ok 为 false。
func (v Value) Text() (text string, ok bool) { return v.s, v.kind == String }

// With 返回把对象里已有键 key 的值换成 value 的副本（Map#put 已有键，位置不变）；不是对象或没有该键时原样返回。
func (v Value) With(key string, value Value) Value {
	if v.kind != Object {
		return v
	}
	for i, k := range v.keys {
		if k == key {
			items := append([]Value(nil), v.items...)
			items[i] = value
			v.items = items
			return v
		}
	}
	return v
}

// Keys 对象的键，按 LinkedHashMap 的顺序。
func (v Value) Keys() []string { return v.keys }

// Len 对象或数组的成员数。
func (v Value) Len() int { return len(v.items) }

// Index 数组（或对象按顺序）的第 i 个值。
func (v Value) Index(i int) Value { return v.items[i] }

// Jackson 2.21.4 StreamReadConstraints 的默认上限，超出时按 JSON 处理异常（yudao 系统异常）。
const (
	maxDepth     = 1000
	maxNumberLen = 1000
	maxNameLen   = 50_000
	maxStringLen = 20_000_000
)

// ErrLimit 超出 Jackson 的读取上限（嵌套深度、数字长度、字符串长度）。
var ErrLimit = errors.New("JSON 超出 Jackson 的读取上限")

var errSyntax = errors.New("JSON 格式不正确")

// Parse 读取一段语法合法的 JSON（字符串里的非法代理项已按 encoding/json 换成 U+FFFD）。depth 是这个值外层已有的
// 对象、数组层数（请求体根对象的成员为 1），用于 Jackson 的嵌套深度上限。
func Parse(raw []byte, depth int) (Value, error) {
	decoder := stdjson.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	return parseValue(decoder, depth)
}

func parseValue(decoder *stdjson.Decoder, depth int) (Value, error) {
	token, err := decoder.Token()
	if err != nil {
		return Value{}, err
	}
	switch t := token.(type) {
	case nil:
		return Value{}, nil
	case bool:
		return Value{kind: Bool, b: t}, nil
	case string:
		if utf16Len(t) > maxStringLen {
			return Value{}, ErrLimit
		}
		return Value{kind: String, s: t}, nil
	case stdjson.Number:
		return parseNumber(string(t))
	case stdjson.Delim:
		if depth+1 > maxDepth {
			return Value{}, ErrLimit
		}
		switch t {
		case '{':
			object := Value{kind: Object, keys: []string{}, items: []Value{}}
			index := map[string]int{}
			for decoder.More() {
				keyToken, err := decoder.Token()
				if err != nil {
					return Value{}, err
				}
				key, _ := keyToken.(string)
				// Spring 按字节把请求体交给 Jackson（UTF8StreamJsonParser）：属性名按解码后的 UTF-8 字节数计（ASCII 50000、
				// 中文 16666、emoji 12500 个为止），字符串值按 UTF-16 码元计（maxStringLen）。实跑见
				// output/go/jackson-name-limit.Af0IO0。库里 JSON 列由 String 读取（按字符计），列宽 255，碰不到上限。
				if len(key) > maxNameLen {
					return Value{}, ErrLimit
				}
				item, err := parseValue(decoder, depth+1)
				if err != nil {
					return Value{}, err
				}
				// LinkedHashMap#put：已有的键位置不变、值替换
				if i, ok := index[key]; ok {
					object.items[i] = item
				} else {
					index[key] = len(object.keys)
					object.keys = append(object.keys, key)
					object.items = append(object.items, item)
				}
			}
			if _, err := decoder.Token(); err != nil {
				return Value{}, err
			}
			return object, nil
		case '[':
			array := Value{kind: Array, items: []Value{}}
			for decoder.More() {
				item, err := parseValue(decoder, depth+1)
				if err != nil {
					return Value{}, err
				}
				array.items = append(array.items, item)
			}
			if _, err := decoder.Token(); err != nil {
				return Value{}, err
			}
			return array, nil
		}
	}
	return Value{}, errSyntax
}

func utf16Len(text string) int {
	n := 0
	for _, r := range text {
		if r >= 0x10000 {
			n += 2
		} else {
			n++
		}
	}
	return n
}

// parseNumber JsonParser#getNumberType：整数按能装下的最小类型（int、long、BigInteger），其余为 double。
func parseNumber(text string) (Value, error) {
	digits := 0
	for i := 0; i < len(text); i++ {
		if text[i] >= '0' && text[i] <= '9' {
			digits++
		}
	}
	if digits > maxNumberLen {
		return Value{}, ErrLimit
	}
	if !strings.ContainsAny(text, ".eE") {
		if n, err := strconv.ParseInt(text, 10, 64); err == nil {
			if n >= math.MinInt32 && n <= math.MaxInt32 {
				return Value{kind: Int, i: n}, nil
			}
			return Value{kind: Long, i: n}, nil
		}
		number, ok := new(big.Int).SetString(text, 10)
		if !ok {
			return Value{}, errSyntax
		}
		return Value{kind: BigInt, s: number.String()}, nil
	}
	f, err := strconv.ParseFloat(text, 64)
	if err != nil && !errors.Is(err, strconv.ErrRange) {
		return Value{}, errSyntax
	}
	return Value{kind: Double, f: f}, nil
}

// 超出 JavaScript 安全整数范围的 Long 写成字符串（yudao NumberSerializer 的开区间判断）。
const (
	maxSafeInteger = 9007199254740991
	minSafeInteger = -9007199254740991
)

// MarshalJSON yudao ObjectMapper 写出 Map<String, Object> 时的 JSON。
func (v Value) MarshalJSON() ([]byte, error) {
	var builder strings.Builder
	v.writeJSON(&builder)
	return []byte(builder.String()), nil
}

// JSON 同 MarshalJSON，返回字符串。
func (v Value) JSON() string {
	var builder strings.Builder
	v.writeJSON(&builder)
	return builder.String()
}

func (v Value) writeJSON(builder *strings.Builder) {
	switch v.kind {
	case Null:
		builder.WriteString("null")
	case Bool:
		builder.WriteString(strconv.FormatBool(v.b))
	case String:
		WriteString(builder, v.s)
	case Int:
		builder.WriteString(strconv.FormatInt(v.i, 10))
	case Long:
		if v.i > minSafeInteger && v.i < maxSafeInteger {
			builder.WriteString(strconv.FormatInt(v.i, 10))
		} else {
			WriteString(builder, strconv.FormatInt(v.i, 10))
		}
	case BigInt:
		builder.WriteString(v.s)
	case Double:
		text := DoubleString(v.f)
		if math.IsInf(v.f, 0) || math.IsNaN(v.f) {
			WriteString(builder, text)
		} else {
			builder.WriteString(text)
		}
	case Object:
		builder.WriteByte('{')
		for i, key := range v.keys {
			if i > 0 {
				builder.WriteByte(',')
			}
			WriteString(builder, key)
			builder.WriteByte(':')
			v.items[i].writeJSON(builder)
		}
		builder.WriteByte('}')
	case Array:
		builder.WriteByte('[')
		for i, item := range v.items {
			if i > 0 {
				builder.WriteByte(',')
			}
			item.writeJSON(builder)
		}
		builder.WriteByte(']')
	default:
		panic(fmt.Sprintf("javajson: 未知类型 %d", v.kind))
	}
}

// JavaString Object#toString（String.valueOf）：null 为 "null"。
func (v Value) JavaString() string {
	var builder strings.Builder
	v.writeJava(&builder)
	return builder.String()
}

func (v Value) writeJava(builder *strings.Builder) {
	switch v.kind {
	case Null:
		builder.WriteString("null")
	case Bool:
		builder.WriteString(strconv.FormatBool(v.b))
	case String:
		builder.WriteString(v.s)
	case Int, Long:
		builder.WriteString(strconv.FormatInt(v.i, 10))
	case BigInt:
		builder.WriteString(v.s)
	case Double:
		builder.WriteString(DoubleString(v.f))
	case Object:
		// AbstractMap#toString
		builder.WriteByte('{')
		for i, key := range v.keys {
			if i > 0 {
				builder.WriteString(", ")
			}
			builder.WriteString(key)
			builder.WriteByte('=')
			v.items[i].writeJava(builder)
		}
		builder.WriteByte('}')
	case Array:
		// AbstractCollection#toString
		builder.WriteByte('[')
		for i, item := range v.items {
			if i > 0 {
				builder.WriteString(", ")
			}
			item.writeJava(builder)
		}
		builder.WriteByte(']')
	}
}

// DoubleString Java Double#toString 的格式：10^-3 <= |d| < 10^7 用定点小数（至少一位小数），否则用
// `d.dddE±n`；数字取能还原该 double 的最短十进制；非有限值为 NaN、Infinity、-Infinity。JDK 17 的 FloatingDecimal
// 个别值不是最短（如 1e23 输出 9.999999999999999E22），这类值与 Java 不同，见 go/AGENTS.md 第 13 节。
func DoubleString(value float64) string {
	switch {
	case math.IsNaN(value):
		return "NaN"
	case math.IsInf(value, 1):
		return "Infinity"
	case math.IsInf(value, -1):
		return "-Infinity"
	case value == 0:
		if math.Signbit(value) {
			return "-0.0"
		}
		return "0.0"
	}
	sign := ""
	if value < 0 {
		sign = "-"
		value = -value
	}
	// 最短十进制：digits 是有效数字，exp 使 value = 0.digits × 10^exp
	formatted := strconv.FormatFloat(value, 'e', -1, 64) // d.ddde±xx
	if !strings.Contains(formatted, ".") {
		// Java 至少输出两位有效数字：最短只有一位时取最接近的两位（能还原时），如 Double.MIN_VALUE 是 4.9E-324
		if two := strconv.FormatFloat(value, 'e', 1, 64); mustParse(two) == value {
			formatted = two
		}
	}
	mantissa, exponentText, _ := strings.Cut(formatted, "e")
	mantissa = strings.TrimRight(strings.TrimRight(mantissa, "0"), ".")
	if mantissa == "" {
		mantissa = "0"
	}
	digits := strings.Replace(mantissa, ".", "", 1)
	exponent, _ := strconv.Atoi(exponentText)
	if value >= 1e-3 && value < 1e7 {
		point := exponent + 1 // 小数点前的位数
		var intPart, fracPart string
		switch {
		case point <= 0:
			intPart, fracPart = "0", strings.Repeat("0", -point)+digits
		case point >= len(digits):
			intPart, fracPart = digits+strings.Repeat("0", point-len(digits)), "0"
		default:
			intPart, fracPart = digits[:point], digits[point:]
		}
		return sign + intPart + "." + fracPart
	}
	frac := digits[1:]
	if frac == "" {
		frac = "0"
	}
	return sign + digits[:1] + "." + frac + "E" + strconv.Itoa(exponent)
}

func mustParse(text string) float64 {
	value, _ := strconv.ParseFloat(text, 64)
	return value
}

// Quote Jackson 输出的 JSON 字符串字面量（含引号）。
func Quote(text string) string {
	var builder strings.Builder
	WriteString(&builder, text)
	return builder.String()
}

const upperHex = "0123456789ABCDEF"

// WriteString Jackson WriterBasedJsonGenerator 的字符串转义（CharTypes#sOutputEscapes128）：只转义 "、\ 与小于 0x20 的
// 控制字符（\b \t \n \f \r，其余 \u00XX 大写十六进制），其它字符原样。
func WriteString(builder *strings.Builder, text string) {
	builder.WriteByte('"')
	for _, r := range text {
		switch {
		case r == '"' || r == '\\':
			builder.WriteByte('\\')
			builder.WriteRune(r)
		case r == '\b':
			builder.WriteString(`\b`)
		case r == '\t':
			builder.WriteString(`\t`)
		case r == '\n':
			builder.WriteString(`\n`)
		case r == '\f':
			builder.WriteString(`\f`)
		case r == '\r':
			builder.WriteString(`\r`)
		case r < 0x20:
			builder.WriteString(`\u00`)
			builder.WriteByte(upperHex[r>>4])
			builder.WriteByte(upperHex[r&0xF])
		default:
			builder.WriteRune(r)
		}
	}
	builder.WriteByte('"')
}
