package sms

// 渠道客户端用到的 Java / Hutool 语义：HashMap 遍历顺序、LinkedHashMap 去重、Hutool JSON 的读取与写出、
// JSONObject 的取值转换（getStr、getBool、getInt、getLong、getLocalDateTime）以及若干 JDK 字符串与时间解析。
// 期望值来自 output/go/sms-probe 下 Java 探针的实测输出（Hutool 5.8.48、JDK 17）。

import (
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"math/big"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf16"

	"yudao-server-family/go/internal/framework/javajson"
)

// ========== java.util.HashMap 的遍历顺序 ==========

// javaStringHash String#hashCode：按 UTF-16 码元计算。
func javaStringHash(text string) uint32 {
	var hash uint32
	for _, unit := range utf16.Encode([]rune(text)) {
		hash = 31*hash + uint32(unit)
	}
	return hash
}

type hashEntry[V any] struct {
	key   string
	hash  uint32
	value V
}

// javaHashMap java.util.HashMap<String, V> 的桶结构：初始容量 16、负载因子 0.75，put 在桶尾追加，键已存在时原地替换
// 值，扩容时每个桶按原顺序拆成低位、高位两个桶。不实现红黑树化（桶内达到 8 个且容量不小于 64 才会发生，遍历顺序
// 因此可能与 Java 不同，模板参数不会碰到）。
type javaHashMap[V any] struct {
	table     [][]*hashEntry[V]
	size      int
	threshold int
}

func (m *javaHashMap[V]) resize() {
	if m.table == nil {
		m.table = make([][]*hashEntry[V], 16)
		m.threshold = 12
		return
	}
	capacity := len(m.table) * 2
	table := make([][]*hashEntry[V], capacity)
	for _, bucket := range m.table {
		for _, entry := range bucket {
			index := entry.hash & uint32(capacity-1)
			table[index] = append(table[index], entry)
		}
	}
	m.table = table
	m.threshold *= 2
}

func (m *javaHashMap[V]) put(key string, value V) {
	hash := javaStringHash(key)
	hash ^= hash >> 16
	if m.table == nil {
		m.resize()
	}
	index := hash & uint32(len(m.table)-1)
	for _, entry := range m.table[index] {
		if entry.key == key {
			entry.value = value
			return
		}
	}
	m.table[index] = append(m.table[index], &hashEntry[V]{key: key, hash: hash, value: value})
	m.size++
	if m.size > m.threshold {
		m.resize()
	}
}

// each 按 HashMap 的遍历顺序（桶序，桶内按插入序）访问。
func (m *javaHashMap[V]) each(visit func(key string, value V)) {
	for _, bucket := range m.table {
		for _, entry := range bucket {
			visit(entry.key, entry.value)
		}
	}
}

// hashMapEntries Hutool CollStreamUtil.toMap(list, KeyValue::getKey, KeyValue::getValue) 得到的 HashMap 的遍历顺序：
// 重复的键在原位置换成后面的值。
func hashMapEntries(params []KeyValue) []KeyValue {
	var m javaHashMap[javajson.Value]
	for _, param := range params {
		m.put(param.Key, param.Value)
	}
	entries := make([]KeyValue, 0, m.size)
	m.each(func(key string, value javajson.Value) {
		entries = append(entries, KeyValue{Key: key, Value: value})
	})
	return entries
}

// linkedMapEntries yudao MapUtils.convertMap 得到的 LinkedHashMap 的遍历顺序：重复的键保留第一次出现的位置、取最后的值。
func linkedMapEntries(params []KeyValue) []KeyValue {
	entries := make([]KeyValue, 0, len(params))
	index := make(map[string]int, len(params))
	for _, param := range params {
		if i, ok := index[param.Key]; ok {
			entries[i].Value = param.Value
			continue
		}
		index[param.Key] = len(entries)
		entries = append(entries, param)
	}
	return entries
}

// ========== JDK 字符串与数字 ==========

// javaTrim String#trim：去掉首尾不大于 U+0020 的字符。
func javaTrim(text string) string {
	return strings.TrimFunc(text, func(r rune) bool { return r <= ' ' })
}

// javaSplitSpaceLen text.split(" ").length：没有空格时为 1（含空串），否则去掉末尾的空串。
func javaSplitSpaceLen(text string) int {
	parts := strings.Split(text, " ")
	if len(parts) == 1 {
		return 1
	}
	for len(parts) > 0 && parts[len(parts)-1] == "" {
		parts = parts[:len(parts)-1]
	}
	return len(parts)
}

// subBeforeLastSpace Hutool StrUtil.subBefore(text, " ", true)。
func subBeforeLastSpace(text string) string {
	if text == "" {
		return text
	}
	pos := strings.LastIndex(text, " ")
	switch pos {
	case -1:
		return text
	case 0:
		return ""
	}
	return text[:pos]
}

// subAfterLastSpace Hutool StrUtil.subAfter(text, " ", true)：没有空格或空格在末尾时为空串。
func subAfterLastSpace(text string) string {
	if text == "" {
		return ""
	}
	pos := strings.LastIndex(text, " ")
	if pos == -1 || pos == len(text)-1 {
		return ""
	}
	return text[pos+1:]
}

// javaURLEncode URLEncoder.encode(text, UTF_8)：字母数字与 `.-*_` 原样，空格为 `+`，其余按 UTF-8 字节 %XX（大写）。
func javaURLEncode(text string) string {
	const hex = "0123456789ABCDEF"
	var builder strings.Builder
	for i := 0; i < len(text); i++ {
		c := text[i]
		switch {
		case c >= 'a' && c <= 'z', c >= 'A' && c <= 'Z', c >= '0' && c <= '9', c == '.', c == '-', c == '*', c == '_':
			builder.WriteByte(c)
		case c == ' ':
			builder.WriteByte('+')
		default:
			builder.WriteByte('%')
			builder.WriteByte(hex[c>>4])
			builder.WriteByte(hex[c&0xF])
		}
	}
	return builder.String()
}

// percentCode 阿里云签名用的编码：表单编码后 `+`→`%20`、`*`→`%2A`、`%7E`→`~`。
func percentCode(text string) string {
	text = javaURLEncode(text)
	text = strings.ReplaceAll(text, "+", "%20")
	text = strings.ReplaceAll(text, "*", "%2A")
	return strings.ReplaceAll(text, "%7E", "~")
}

// javaDigit Character.digit(r, 10)：Unicode 十进制数字（Nd）的值，不是数字为 -1。
func javaDigit(r rune) int {
	if r >= '0' && r <= '9' {
		return int(r - '0')
	}
	if r < 0x80 || !unicode.IsDigit(r) {
		return -1
	}
	for _, rng := range unicode.Nd.R16 {
		if uint32(r) >= uint32(rng.Lo) && uint32(r) <= uint32(rng.Hi) && rng.Stride == 1 {
			return int(uint32(r)-uint32(rng.Lo)) % 10
		}
	}
	for _, rng := range unicode.Nd.R32 {
		if uint32(r) >= rng.Lo && uint32(r) <= rng.Hi && rng.Stride == 1 {
			return int(uint32(r)-rng.Lo) % 10
		}
	}
	return -1
}

func numberFormatError(message string) error {
	return &JavaError{Class: "NumberFormatException", Message: message}
}

// javaParseInteger Long.valueOf / Integer.valueOf(String) 的解析与异常文案：text 为 nil 对应 Java null。
func javaParseInteger(text *string, bits int) (int64, error) {
	if text == nil {
		return 0, numberFormatError("Cannot parse null string")
	}
	fail := func() (int64, error) {
		return 0, numberFormatError("For input string: \"" + *text + "\"")
	}
	runes := []rune(*text)
	if len(runes) == 0 {
		return fail()
	}
	negative := false
	start := 0
	if runes[0] == '-' || runes[0] == '+' {
		negative = runes[0] == '-'
		start = 1
		if len(runes) == 1 {
			return fail()
		}
	}
	limit := new(big.Int).Lsh(big.NewInt(1), uint(bits-1))
	if !negative {
		limit.Sub(limit, big.NewInt(1))
	}
	value := new(big.Int)
	ten := big.NewInt(10)
	for _, r := range runes[start:] {
		digit := javaDigit(r)
		if digit < 0 {
			return fail()
		}
		value.Mul(value, ten)
		value.Add(value, big.NewInt(int64(digit)))
		if value.Cmp(limit) > 0 {
			return fail()
		}
	}
	if negative {
		value.Neg(value)
	}
	return value.Int64(), nil
}

// ========== java.time.Instant#parse ==========

var instantPattern = regexp.MustCompile(`^([+-]\d{5,10}|[+-]?\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2}):(\d{2})(?:\.(\d{0,9}))?([Zz]|[+-]\d{2}:\d{2}(?::\d{2})?)$`)

// javaParseInstantUTC Instant.parse(text) 之后取 UTC 的墙上时间（LocalDateTime.ofInstant(.., UTC)）。text 为 nil 对应 Java null
// （NullPointerException）。解析失败的异常消息里的下标只给出 0，Java 会给出实际出错的位置。
func javaParseInstantUTC(text *string) (time.Time, error) {
	if text == nil {
		return time.Time{}, &JavaError{Class: "NullPointerException", Message: "text"}
	}
	fail := func() (time.Time, error) {
		return time.Time{}, &JavaError{
			Class:   "DateTimeParseException",
			Message: "Text '" + *text + "' could not be parsed at index 0",
		}
	}
	match := instantPattern.FindStringSubmatch(*text)
	if match == nil {
		return fail()
	}
	year, err := strconv.Atoi(match[1])
	if err != nil || year > 1_000_000_000 || year < -1_000_000_000 {
		return fail()
	}
	month, _ := strconv.Atoi(match[2])
	day, _ := strconv.Atoi(match[3])
	hour, _ := strconv.Atoi(match[4])
	minute, _ := strconv.Atoi(match[5])
	second, _ := strconv.Atoi(match[6])
	nano := 0
	if fraction := match[7]; fraction != "" {
		nano, _ = strconv.Atoi(fraction + strings.Repeat("0", 9-len(fraction)))
	}
	if month < 1 || month > 12 || day < 1 || minute > 59 || second > 60 {
		return fail()
	}
	// 闰秒 60 按 59 秒处理；24:00:00 是次日零点
	if second == 60 {
		second = 59
	}
	extraDay := false
	if hour == 24 {
		if minute != 0 || second != 0 || nano != 0 {
			return fail()
		}
		hour, extraDay = 0, true
	} else if hour > 23 {
		return fail()
	}
	checked := time.Date(year, time.Month(month), day, 0, 0, 0, 0, time.UTC)
	if checked.Day() != day || int(checked.Month()) != month {
		return fail()
	}
	offset := 0
	if zone := match[8]; zone != "Z" && zone != "z" {
		sign := 1
		if zone[0] == '-' {
			sign = -1
		}
		offsetHour, _ := strconv.Atoi(zone[1:3])
		offsetMinute, _ := strconv.Atoi(zone[4:6])
		offsetSecond := 0
		if len(zone) == 9 {
			offsetSecond, _ = strconv.Atoi(zone[7:9])
		}
		if offsetHour > 18 || offsetMinute > 59 || offsetSecond > 59 || (offsetHour == 18 && (offsetMinute > 0 || offsetSecond > 0)) {
			return fail()
		}
		offset = sign * (offsetHour*3600 + offsetMinute*60 + offsetSecond)
	}
	result := time.Date(year, time.Month(month), day, hour, minute, second, nano, time.UTC)
	if extraDay {
		result = result.AddDate(0, 0, 1)
	}
	return result.Add(-time.Duration(offset) * time.Second), nil
}

// ========== Hutool JSON ==========

type jkind uint8

const (
	jNull    jkind = iota
	jBool          // Boolean
	jString        // String
	jInt           // Integer 或 Long：s 是十进制文本
	jDecimal       // BigDecimal：s 是 JSON 里的数字文本
	jRaw           // 已按 Hutool 写出规则渲染的数字文本（来自 Java Double），只用于写出
	jObject        // JSONObject（有序）
	jArray         // JSONArray
)

// jval Hutool 读到的 JSON 值。对象保持键的出现顺序，重复的键保留第一次的位置、取最后的值。
type jval struct {
	kind  jkind
	b     bool
	s     string
	keys  []string
	items []jval
}

func jsonException(message string) error {
	return &JavaError{Class: "JSONException", Message: message}
}

func classCastException(from string) error {
	return &JavaError{
		Class:   "ClassCastException",
		Message: "class " + from + " cannot be cast to class cn.hutool.json.JSONObject",
	}
}

// 对应 Java 空指针时 JDK 17 的详细消息，只给出能确定的调用点。
func nullPointer(message string) error {
	return &JavaError{Class: "NullPointerException", Message: message}
}

const maxJSONDepth = 1000

type jparser struct {
	decoder  *json.Decoder
	dropNull bool
}

// hutoolBlank CharUtil.isBlankChar：Hutool trim、isBlank 认作空白的字符。
func hutoolBlank(r rune) bool {
	return unicode.IsSpace(r) || r == 0xA0 || r == 0x2007 || r == 0x202F || r == 0xFEFF || r == 0x202A || r == 0 ||
		r == 0x3164 || r == 0x2800 || unicode.Is(unicode.Zs, r)
}

func hutoolTrim(text string) string {
	return strings.TrimFunc(text, hutoolBlank)
}

// hutoolParseJSON JSONUtil.parseObj(text)（asArray 为 false）或 JSONUtil.parseArray(text)。解析对象时保留 null 成员；
// 解析数组时丢弃 null 成员与 null 元素（Hutool 此时按忽略 null 创建）。只接受标准 JSON：Hutool 另外容忍单引号、无引号的键、
// 尾逗号、XML 等，这里一律按解析失败处理。文本后面多余的内容与 Hutool 一样被忽略。
func hutoolParseJSON(text string, asArray bool) (jval, error) {
	text = hutoolTrim(text)
	want := byte('{')
	if asArray {
		want = '['
	}
	if text == "" || text[0] != want {
		if asArray {
			return jval{}, jsonException("A JSONArray text must start with '['")
		}
		return jval{}, jsonException("A JSONObject text must begin with '{'")
	}
	decoder := json.NewDecoder(strings.NewReader(text))
	decoder.UseNumber()
	parser := &jparser{decoder: decoder, dropNull: asArray}
	value, err := parser.value(0)
	if err != nil {
		return jval{}, jsonException("JSON 格式不正确")
	}
	return value, nil
}

var errJSONSyntax = errors.New("JSON 格式不正确")

func (p *jparser) value(depth int) (jval, error) {
	token, err := p.decoder.Token()
	if err != nil {
		return jval{}, err
	}
	switch t := token.(type) {
	case nil:
		return jval{kind: jNull}, nil
	case bool:
		return jval{kind: jBool, b: t}, nil
	case string:
		return jval{kind: jString, s: t}, nil
	case json.Number:
		return classifyNumber(string(t)), nil
	case json.Delim:
		if depth+1 > maxJSONDepth {
			return jval{}, errJSONSyntax
		}
		switch t {
		case '{':
			object := jval{kind: jObject}
			index := map[string]int{}
			for p.decoder.More() {
				keyToken, err := p.decoder.Token()
				if err != nil {
					return jval{}, err
				}
				key, _ := keyToken.(string)
				item, err := p.value(depth + 1)
				if err != nil {
					return jval{}, err
				}
				if i, ok := index[key]; ok {
					object.items[i] = item
					continue
				}
				index[key] = len(object.keys)
				object.keys = append(object.keys, key)
				object.items = append(object.items, item)
			}
			if _, err := p.decoder.Token(); err != nil {
				return jval{}, err
			}
			if p.dropNull {
				object = dropNullMembers(object)
			}
			return object, nil
		case '[':
			array := jval{kind: jArray}
			for p.decoder.More() {
				item, err := p.value(depth + 1)
				if err != nil {
					return jval{}, err
				}
				if p.dropNull && item.kind == jNull {
					continue
				}
				array.items = append(array.items, item)
			}
			if _, err := p.decoder.Token(); err != nil {
				return jval{}, err
			}
			return array, nil
		}
	}
	return jval{}, errJSONSyntax
}

func dropNullMembers(object jval) jval {
	kept := jval{kind: jObject}
	for i, item := range object.items {
		if item.kind == jNull {
			continue
		}
		kept.keys = append(kept.keys, object.keys[i])
		kept.items = append(kept.items, item)
	}
	return kept
}

// classifyNumber Hutool JSONTokener 对数字的归类：没有小数点与指数的按 Integer、Long；超出 Long 与 `-0` 是字符串；
// 其余是 BigDecimal。
func classifyNumber(text string) jval {
	if !strings.ContainsAny(text, ".eE") {
		if text == "-0" {
			return jval{kind: jString, s: text}
		}
		if n, err := strconv.ParseInt(text, 10, 64); err == nil {
			return jval{kind: jInt, s: strconv.FormatInt(n, 10)}
		}
		return jval{kind: jString, s: text}
	}
	return jval{kind: jDecimal, s: text}
}

// get JSONObject#get(key)：不是对象或没有该键时 ok 为 false（对应 Java null）；键存在而值为 JSON null 时 ok 为 true。
func (v jval) get(key string) (jval, bool) {
	if v.kind != jObject {
		return jval{}, false
	}
	for i, k := range v.keys {
		if k == key {
			return v.items[i], true
		}
	}
	return jval{}, false
}

func (v jval) containsKey(key string) bool {
	_, ok := v.get(key)
	return ok
}

// bigDec java.math.BigDecimal：unscaled × 10^-scale。
type bigDec struct {
	unscaled *big.Int
	scale    int
}

var decimalPattern = regexp.MustCompile(`^(-?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$`)

// maxNumberText 数字文本的长度上限，更长的不按 BigDecimal 处理（回调接口不需要登录，避免超长数字拖慢解析）。
const maxNumberText = 4096

func parseBigDec(text string) (bigDec, bool) {
	if len(text) > maxNumberText {
		return bigDec{}, false
	}
	match := decimalPattern.FindStringSubmatch(text)
	if match == nil {
		return bigDec{}, false
	}
	digits := match[2] + match[3]
	unscaled, ok := new(big.Int).SetString(digits, 10)
	if !ok {
		return bigDec{}, false
	}
	if match[1] == "-" {
		unscaled.Neg(unscaled)
	}
	scale := len(match[3])
	if match[4] != "" {
		exponent, err := strconv.Atoi(match[4])
		if err != nil || exponent > math.MaxInt32 || exponent < -math.MaxInt32 {
			return bigDec{}, false
		}
		scale -= exponent
	}
	return bigDec{unscaled: unscaled, scale: scale}, true
}

// javaString BigDecimal#toString。
func (d bigDec) javaString() string {
	digits := new(big.Int).Abs(d.unscaled).String()
	sign := ""
	if d.unscaled.Sign() < 0 {
		sign = "-"
	}
	if d.scale == 0 {
		return sign + digits
	}
	adjusted := -int64(d.scale) + int64(len(digits)-1)
	if d.scale > 0 && adjusted >= -6 {
		if pad := d.scale - len(digits); pad >= 0 {
			return sign + "0." + strings.Repeat("0", pad) + digits
		}
		return sign + digits[:len(digits)-d.scale] + "." + digits[len(digits)-d.scale:]
	}
	text := digits[:1]
	if len(digits) > 1 {
		text += "." + digits[1:]
	}
	text += "E"
	if adjusted >= 0 {
		text += "+"
	}
	return sign + text + strconv.FormatInt(adjusted, 10)
}

// maxPlainScale 写成不带指数的文本时允许的小数位数 / 补零个数，超出时退回 BigDecimal#toString（Java 会写出巨大的文本）。
const maxPlainScale = 100_000

// strippedPlain NumberUtil.toStr(BigDecimal, true)：stripTrailingZeros().toPlainString()。
func (d bigDec) strippedPlain() string {
	if d.unscaled.Sign() == 0 {
		return "0"
	}
	sign := ""
	if d.unscaled.Sign() < 0 {
		sign = "-"
	}
	all := new(big.Int).Abs(d.unscaled).String()
	digits := strings.TrimRight(all, "0")
	scale := d.scale - (len(all) - len(digits))
	if scale > maxPlainScale || -scale > maxPlainScale {
		return d.javaString()
	}
	switch {
	case scale <= 0:
		return sign + digits + strings.Repeat("0", -scale)
	case scale >= len(digits):
		return sign + "0." + strings.Repeat("0", scale-len(digits)) + digits
	}
	return sign + digits[:len(digits)-scale] + "." + digits[len(digits)-scale:]
}

// truncated Number#longValue 之前的整数部分：小数向零取整。
func (d bigDec) truncated() *big.Int {
	switch {
	case d.scale > 0:
		if d.scale > 5000 {
			return new(big.Int)
		}
		divisor := new(big.Int).Exp(big.NewInt(10), big.NewInt(int64(d.scale)), nil)
		return new(big.Int).Quo(d.unscaled, divisor)
	case d.scale < 0:
		// 乘以 10^k，k 不小于 64 时低 64 位恒为 0
		if -d.scale >= 64 {
			return new(big.Int)
		}
		multiplier := new(big.Int).Exp(big.NewInt(10), big.NewInt(int64(-d.scale)), nil)
		return new(big.Int).Mul(d.unscaled, multiplier)
	}
	return new(big.Int).Set(d.unscaled)
}

var mask64 = new(big.Int).SetUint64(math.MaxUint64)

func wrapInt64(value *big.Int) int64 {
	return int64(new(big.Int).And(value, mask64).Uint64())
}

// ========== Hutool JSON 写出 ==========

// hutoolQuote JSONUtil.quote：只转义 `"`、`\`、\b \t \n \f \r，以及 U+0000–U+001F、U+0080–U+00A0、U+2000–U+2010、
// U+2028–U+202F、U+2066–U+206F（\u 加小写十六进制）；`/` 与 U+007F 不转义，增补平面的字符原样。
func hutoolQuote(builder *strings.Builder, text string) {
	builder.WriteByte('"')
	for _, r := range text {
		switch {
		case r == '\\' || r == '"':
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
		case r < 0x20, r >= 0x80 && r <= 0xA0, r >= 0x2000 && r <= 0x2010, r >= 0x2028 && r <= 0x202F, r >= 0x2066 && r <= 0x206F:
			fmt.Fprintf(builder, `\u%04x`, r)
		default:
			builder.WriteRune(r)
		}
	}
	builder.WriteByte('"')
}

func hutoolQuoteString(text string) string {
	var builder strings.Builder
	hutoolQuote(&builder, text)
	return builder.String()
}

// writeHutool JSONObject / JSONArray#toString。ignoreNull 为 true 时跳过 null 成员与 null 元素（toJsonStr 的默认配置），
// false 时写出 null（从文本解析出来的对象）。
func (v jval) writeHutool(builder *strings.Builder, ignoreNull bool) {
	switch v.kind {
	case jNull:
		builder.WriteString("null")
	case jBool:
		builder.WriteString(strconv.FormatBool(v.b))
	case jString:
		hutoolQuote(builder, v.s)
	case jInt, jRaw:
		builder.WriteString(v.s)
	case jDecimal:
		if d, ok := parseBigDec(v.s); ok {
			builder.WriteString(d.strippedPlain())
		} else {
			builder.WriteString(v.s)
		}
	case jObject:
		builder.WriteByte('{')
		first := true
		for i, key := range v.keys {
			if ignoreNull && v.items[i].kind == jNull {
				continue
			}
			if !first {
				builder.WriteByte(',')
			}
			first = false
			hutoolQuote(builder, key)
			builder.WriteByte(':')
			v.items[i].writeHutool(builder, ignoreNull)
		}
		builder.WriteByte('}')
	case jArray:
		builder.WriteByte('[')
		first := true
		for _, item := range v.items {
			if ignoreNull && item.kind == jNull {
				continue
			}
			if !first {
				builder.WriteByte(',')
			}
			first = false
			item.writeHutool(builder, ignoreNull)
		}
		builder.WriteByte(']')
	}
}

// fromJavaValue 把 Jackson 读到的 Object（javajson.Value）换成 Hutool 写出时的值：Double 按 NumberUtil.toStr 去掉末尾的 0，
// 非有限值在 Hutool 里抛 JSONException。
func fromJavaValue(value javajson.Value) (jval, error) {
	switch value.Kind() {
	case javajson.Null:
		return jval{kind: jNull}, nil
	case javajson.Bool:
		return jval{kind: jBool, b: value.JavaString() == "true"}, nil
	case javajson.String:
		return jval{kind: jString, s: value.JavaString()}, nil
	case javajson.Int, javajson.Long, javajson.BigInt:
		return jval{kind: jInt, s: value.JavaString()}, nil
	case javajson.Double:
		number, err := strconv.ParseFloat(value.JavaString(), 64)
		if err != nil || math.IsInf(number, 0) || math.IsNaN(number) {
			return jval{}, jsonException("JSON does not allow non-finite numbers.")
		}
		text := value.JavaString()
		if strings.Contains(text, ".") && !strings.ContainsAny(text, "eE") {
			text = strings.TrimRight(text, "0")
			text = strings.TrimSuffix(text, ".")
		}
		return jval{kind: jRaw, s: text}, nil
	case javajson.Object:
		object := jval{kind: jObject}
		for i, key := range value.Keys() {
			item, err := fromJavaValue(value.Index(i))
			if err != nil {
				return jval{}, err
			}
			object.keys = append(object.keys, key)
			object.items = append(object.items, item)
		}
		return object, nil
	case javajson.Array:
		array := jval{kind: jArray}
		for i := 0; i < value.Len(); i++ {
			item, err := fromJavaValue(value.Index(i))
			if err != nil {
				return jval{}, err
			}
			array.items = append(array.items, item)
		}
		return array, nil
	}
	return jval{}, jsonException("不支持的值类型")
}

// ========== Hutool 取值转换 ==========

// str JSONObject#getStr / Convert.toStr：null 为 nil，对象与数组是 Hutool 的 JSON 文本（保留 null 成员）。
func (v jval) str() *string {
	var text string
	switch v.kind {
	case jNull:
		return nil
	case jBool:
		text = strconv.FormatBool(v.b)
	case jString, jInt, jRaw:
		text = v.s
	case jDecimal:
		if d, ok := parseBigDec(v.s); ok {
			text = d.javaString()
		} else {
			text = v.s
		}
	default:
		var builder strings.Builder
		v.writeHutool(&builder, false)
		text = builder.String()
	}
	return &text
}

// strOf 对象里某个键的 getStr，缺少键为 nil。
func (v jval) strOf(key string) *string {
	item, ok := v.get(key)
	if !ok {
		return nil
	}
	return item.str()
}

// hutoolTrueSet BooleanUtil.TRUE_SET。
var hutoolTrueSet = map[string]bool{
	"true": true, "yes": true, "y": true, "t": true, "ok": true, "1": true, "on": true, "是": true, "对": true, "真": true,
	"對": true, "√": true,
}

// boolean Convert.toBool(value, null)：null 为 nil；数字不为 0 即真；其余按文本（去空白、转小写）是否在 TRUE_SET 内，
// 不在时为假（不是 nil）。
func (v jval) boolean() *bool {
	var result bool
	switch v.kind {
	case jNull:
		return nil
	case jBool:
		result = v.b
	case jInt:
		result = v.s != "0"
	case jDecimal:
		number, _ := strconv.ParseFloat(v.s, 64)
		result = number != 0
	default:
		text := v.str()
		result = hutoolTrueSet[strings.ToLower(hutoolTrim(*text))]
	}
	return &result
}

// stringToInteger NumberUtil.parseInt / parseLong 的常见路径：去空白后取开头的数字（可带正负号与小数部分，小数向零取整），
// 后面的内容忽略；以 0x 开头按十六进制；超出范围按补码回绕；没有数字为 false。Hutool 另外接受千分位逗号、指数等写法，这里不支持。
func stringToInteger(text string) (*big.Int, bool) {
	text = hutoolTrim(text)
	if text == "" || len(text) > maxNumberText {
		return nil, false
	}
	sign := 1
	body := text
	if body[0] == '-' || body[0] == '+' {
		if body[0] == '-' {
			sign = -1
		}
		body = body[1:]
	}
	if len(body) > 2 && body[0] == '0' && (body[1] == 'x' || body[1] == 'X') {
		value, ok := new(big.Int).SetString(body[2:], 16)
		if !ok {
			return nil, false
		}
		if sign < 0 {
			value.Neg(value)
		}
		return value, true
	}
	end := 0
	for end < len(body) && body[end] >= '0' && body[end] <= '9' {
		end++
	}
	if end == 0 {
		return nil, false
	}
	value, _ := new(big.Int).SetString(body[:end], 10)
	if sign < 0 {
		value.Neg(value)
	}
	return value, true
}

// long JSONObject#getLong：无法转换为 nil；数字取 longValue，布尔为 1 或 0，文本见 stringToInteger。
func (v jval) long() *int64 {
	var value *big.Int
	switch v.kind {
	case jBool:
		if v.b {
			value = big.NewInt(1)
		} else {
			value = new(big.Int)
		}
	case jInt:
		value, _ = new(big.Int).SetString(v.s, 10)
	case jDecimal:
		d, ok := parseBigDec(v.s)
		if !ok {
			return nil
		}
		value = d.truncated()
	case jString:
		var ok bool
		if value, ok = stringToInteger(v.s); !ok {
			return nil
		}
	default:
		return nil
	}
	result := wrapInt64(value)
	return &result
}

// integer JSONObject#getInt：同 long，再取低 32 位。
func (v jval) integer() *int {
	long := v.long()
	if long == nil {
		return nil
	}
	result := int(int32(*long))
	return &result
}

// ========== Hutool Convert.toLocalDateTime ==========

var (
	hutoolTimePattern = regexp.MustCompile(`^\d{1,2}:\d{1,2}(:\d{1,2})?$`)
	hutoolNormPattern = regexp.MustCompile(`^\d{4}-\d{1,2}-\d{1,2}(\s\d{1,2}:\d{1,2}(:\d{1,2})?(.\d{1,6})?)?$`)
	hutoolISOPattern  = regexp.MustCompile(`^(\d{4})-(\d{1,2})-(\d{1,2})T(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?(?:\.(\d{1,6}))?`)
	hutoolNormParts   = regexp.MustCompile(`^(\d{4})-(\d{1,2})-(\d{1,2})(?:\s(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?(?:.(\d{1,6}))?)?`)
	hutoolDateSep     = strings.NewReplacer("/", "-", ".", "-", "年", "-", "月", "-")
	hutoolTimeUnit    = strings.NewReplacer("时", ":", "分", ":", "秒", ":")
)

func atoiLoose(text string) int {
	n, _ := strconv.Atoi(text)
	return n
}

// hutoolParseDate DateUtil.parse(CharSequence) 再取系统时区的墙上时间。字符串里的时区偏移与 `Z` 被忽略，只取墙上时间
// （实测 Hutool 如此）；月、日、时等越界时与 Java 的宽松历法一样向后进位。支持：纯数字（yyyyMMddHHmmss、
// yyyyMMddHHmmssSSS、yyyyMMdd、HHmmss、13 位毫秒时间戳）、HH:mm(:ss)、带 T 的 ISO 形式、yyyy-MM-dd[ HH:mm[:ss[.SSS]]]
// 及其 `/` `.` 年月日时分秒写法；RFC 2822 等其它写法按无法解析处理（Java 会解析）。
func hutoolParseDate(text string, loc *time.Location, now time.Time) (time.Time, bool) {
	text = strings.NewReplacer("日", "", "秒", "").Replace(hutoolTrim(text))
	if text == "" {
		return time.Time{}, false
	}
	allDigits := true
	for _, r := range text {
		if r < '0' || r > '9' {
			allDigits = false
			break
		}
	}
	date := func(y, mo, d, h, mi, s, ms int) (time.Time, bool) {
		return time.Date(y, time.Month(mo), d, h, mi, s, ms*1_000_000, loc), true
	}
	switch {
	case allDigits:
		switch len(text) {
		case 14:
			return date(atoiLoose(text[0:4]), atoiLoose(text[4:6]), atoiLoose(text[6:8]), atoiLoose(text[8:10]), atoiLoose(text[10:12]), atoiLoose(text[12:14]), 0)
		case 17:
			return date(atoiLoose(text[0:4]), atoiLoose(text[4:6]), atoiLoose(text[6:8]), atoiLoose(text[8:10]), atoiLoose(text[10:12]), atoiLoose(text[12:14]), atoiLoose(text[14:17]))
		case 8:
			return date(atoiLoose(text[0:4]), atoiLoose(text[4:6]), atoiLoose(text[6:8]), 0, 0, 0, 0)
		case 6:
			return date(1970, 1, 1, atoiLoose(text[0:2]), atoiLoose(text[2:4]), atoiLoose(text[4:6]), 0)
		case 13:
			millis, _ := strconv.ParseInt(text, 10, 64)
			return time.UnixMilli(millis).In(loc), true
		}
		return time.Time{}, false
	case hutoolTimePattern.MatchString(text):
		parts := strings.Split(text, ":")
		second := 0
		if len(parts) == 3 {
			second = atoiLoose(parts[2])
		}
		today := now.In(loc)
		return date(today.Year(), int(today.Month()), today.Day(), atoiLoose(parts[0]), atoiLoose(parts[1]), second, 0)
	case strings.Contains(text, "T"):
		match := hutoolISOPattern.FindStringSubmatch(text)
		if match == nil {
			return time.Time{}, false
		}
		// 毫秒位按数值读取，位数多时进位（".123456Z" 是 123456 毫秒）
		return date(atoiLoose(match[1]), atoiLoose(match[2]), atoiLoose(match[3]), atoiLoose(match[4]), atoiLoose(match[5]), atoiLoose(match[6]), atoiLoose(match[7]))
	}
	// normalize：日期与时间只能各一段
	var fields []string
	for _, field := range strings.Split(text, " ") {
		if field = hutoolTrim(field); field != "" {
			fields = append(fields, field)
		}
	}
	if len(fields) < 1 || len(fields) > 2 {
		return time.Time{}, false
	}
	normalized := hutoolDateSep.Replace(fields[0])
	if len(fields) == 2 {
		timePart := hutoolTimeUnit.Replace(fields[1])
		timePart = strings.TrimSuffix(timePart, ":")
		timePart = strings.ReplaceAll(timePart, ",", ".")
		normalized += " " + timePart
	}
	if !hutoolNormPattern.MatchString(normalized) {
		return time.Time{}, false
	}
	match := hutoolNormParts.FindStringSubmatch(normalized)
	if match == nil {
		return time.Time{}, false
	}
	millis := 0
	if dot := strings.Index(normalized, "."); dot > 0 && strings.Count(normalized, ":") == 2 {
		fraction := normalized[dot+1:]
		if len(fraction) > 3 {
			fraction = fraction[:3]
		}
		millis = atoiLoose(fraction)
	}
	return date(atoiLoose(match[1]), atoiLoose(match[2]), atoiLoose(match[3]), atoiLoose(match[4]), atoiLoose(match[5]), atoiLoose(match[6]), millis)
}

// localDateTime JSONObject#getLocalDateTime(key, null)：数字按毫秒时间戳，文本按 hutoolParseDate；无法转换为 nil。
func (v jval) localDateTime(loc *time.Location, now time.Time) *time.Time {
	switch v.kind {
	case jInt, jDecimal:
		millis := v.long()
		if millis == nil {
			return nil
		}
		result := time.UnixMilli(*millis).In(loc)
		return &result
	case jString, jBool:
		result, ok := hutoolParseDate(*v.str(), loc, now)
		if !ok {
			return nil
		}
		return &result
	}
	return nil
}

// ========== JSONGetter#getJSONObject / getJSONArray ==========

// object JSONObject#getJSONObject(key) 与 JSONArray#getJSONObject(i) 对值的转换：null 为 nil，对象原样，文本按 JSON 对象解析，
// 数字与布尔是空对象，数组抛 ClassCastException。
func (v jval) object() (*jval, error) {
	switch v.kind {
	case jNull:
		return nil, nil
	case jObject:
		return &v, nil
	case jString:
		parsed, err := hutoolParseJSON(v.s, false)
		if err != nil {
			return nil, err
		}
		return &parsed, nil
	case jArray:
		return nil, classCastException("cn.hutool.json.JSONArray")
	}
	return &jval{kind: jObject}, nil
}

// array JSONObject#getJSONArray(key) 对值的转换：null 为 nil，数组原样，文本按 JSON 数组解析，对象抛 ClassCastException，
// 数字与布尔抛 JSONException。
func (v jval) array() (*jval, error) {
	switch v.kind {
	case jNull:
		return nil, nil
	case jArray:
		return &v, nil
	case jString:
		parsed, err := hutoolParseJSON(v.s, true)
		if err != nil {
			return nil, err
		}
		return &parsed, nil
	case jObject:
		return nil, &JavaError{
			Class:   "ClassCastException",
			Message: "class cn.hutool.json.JSONObject cannot be cast to class cn.hutool.json.JSONArray",
		}
	}
	return nil, jsonException("JSONArray initial value should be a string or collection or array.")
}

// objectAt JSONArray#getJSONObject(i)：越界与 null 元素都是 nil。
func (v jval) objectAt(i int) (*jval, error) {
	if v.kind != jArray || i < 0 || i >= len(v.items) {
		return nil, nil
	}
	return v.items[i].object()
}

// objectOf JSONObject#getJSONObject(key)：缺少键与 null 为 nil。
func (v jval) objectOf(key string) (*jval, error) {
	item, ok := v.get(key)
	if !ok {
		return nil, nil
	}
	return item.object()
}

// arrayOf JSONObject#getJSONArray(key)：缺少键与 null 为 nil。
func (v jval) arrayOf(key string) (*jval, error) {
	item, ok := v.get(key)
	if !ok {
		return nil, nil
	}
	return item.array()
}
