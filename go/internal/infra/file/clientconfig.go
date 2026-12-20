package file

import (
	"bytes"
	stdjson "encoding/json"
	"errors"
	"fmt"
	"math"
	"math/big"
	"strconv"
	"strings"
	"unicode"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/common/util/json"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/enums"
)

// 各存储器配置类的完整类名，即配置 JSON 的 `@class`（FileClientConfig 的 @JsonSubTypes）。
const classPrefix = "cn.iocoder.yudao.module.infra.framework.file.core.client."

type fieldKind int

const (
	kindString fieldKind = iota
	kindInt              // Integer
	kindBool             // Boolean
)

// configField 配置类的一个字段，按 Java 声明顺序排列（Jackson 输出顺序）。
type configField struct {
	name string
	kind fieldKind
}

// configClass 一个存储器的配置类。
type configClass struct {
	storage int
	name    string // 完整类名
	fields  []configField
}

var configClasses = []configClass{
	{enums.FileStorageDB, classPrefix + "db.DBFileClientConfig", []configField{{"domain", kindString}}},
	{enums.FileStorageLocal, classPrefix + "local.LocalFileClientConfig", []configField{
		{"basePath", kindString}, {"domain", kindString}}},
	{enums.FileStorageFTP, classPrefix + "ftp.FtpFileClientConfig", []configField{
		{"basePath", kindString}, {"domain", kindString}, {"host", kindString}, {"port", kindInt},
		{"username", kindString}, {"password", kindString}, {"mode", kindString}}},
	{enums.FileStorageSFTP, classPrefix + "sftp.SftpFileClientConfig", []configField{
		{"basePath", kindString}, {"domain", kindString}, {"host", kindString}, {"port", kindInt},
		{"username", kindString}, {"password", kindString}}},
	{enums.FileStorageS3, classPrefix + "s3.S3FileClientConfig", []configField{
		{"endpoint", kindString}, {"domain", kindString}, {"bucket", kindString}, {"accessKey", kindString},
		{"accessSecret", kindString}, {"enablePathStyleAccess", kindBool}, {"enablePublicAccess", kindBool},
		{"region", kindString}}},
}

func classOfStorage(storage int) *configClass {
	for i := range configClasses {
		if configClasses[i].storage == storage {
			return &configClasses[i]
		}
	}
	return nil
}

// ClientConfig 一个文件存储器的配置（Java FileClientConfig 的某个子类）。值为 nil、string、int32 或 bool。
type ClientConfig struct {
	class  *configClass
	values map[string]any
}

// Storage 配置类对应的存储器。
func (c ClientConfig) Storage() int {
	return c.class.storage
}

func (c ClientConfig) str(name string) string {
	value, _ := c.values[name].(string)
	return value
}

// boolean Boolean 字段：未设置（null）时 set 为 false。
func (c ClientConfig) boolean(name string) (value, set bool) {
	value, set = c.values[name].(bool)
	return value, set
}

// integer Integer 字段：未设置（null）时 set 为 false。
func (c ClientConfig) integer(name string) (value int32, set bool) {
	value, set = c.values[name].(int32)
	return value, set
}

// MarshalJSON 按 Jackson 输出：`@class` 在前，其余字段按声明顺序，null 照常输出。
func (c ClientConfig) MarshalJSON() ([]byte, error) {
	var buf bytes.Buffer
	buf.WriteString(`{"@class":`)
	buf.WriteString(json.Quote(c.class.name))
	for _, field := range c.class.fields {
		buf.WriteByte(',')
		buf.WriteString(json.Quote(field.name))
		buf.WriteByte(':')
		switch value := c.values[field.name].(type) {
		case nil:
			buf.WriteString("null")
		case string:
			buf.WriteString(json.Quote(value))
		case int32:
			buf.WriteString(strconv.FormatInt(int64(value), 10))
		case bool:
			buf.WriteString(strconv.FormatBool(value))
		default:
			return nil, fmt.Errorf("文件配置字段 %s 的值类型 %T 不支持", field.name, value)
		}
	}
	buf.WriteByte('}')
	return buf.Bytes(), nil
}

// errUnknownStorage storage 不在 FileStorageEnum 里：Java getByStorage 返回 null 后 NPE，按系统异常。
var errUnknownStorage = errors.New("未知的文件存储器")

// parseClientConfig FileConfigServiceImpl#parseClientConfig：请求里的 config（Map）先经 Jackson 输出，再由 hutool
// JSONUtil.toBean 转成 storage 对应的配置类（字段按名称匹配，未知键与 `@class` 忽略，类型按 hutool 转换），最后校验。
func parseClientConfig(storage int, raw map[string]any) (ClientConfig, error) {
	class := classOfStorage(storage)
	if class == nil {
		return ClientConfig{}, errUnknownStorage
	}
	config, err := convertConfig(class, raw)
	if err != nil {
		return ClientConfig{}, err
	}
	if message := config.violation(); message != "" {
		return ClientConfig{}, exception.InvalidParam(message)
	}
	return config, nil
}

// errBlankStoredConfig 库里的 config 是空白文本：读成 null 后按它创建客户端，Java 在工厂里 NPE，按系统异常。
var errBlankStoredConfig = errors.New("文件配置的 config 为空")

// readStoredConfig MyBatis-Plus 3.5.18.1 AbstractJsonTypeHandler#getNullableResult：StringUtils.isBlank（Character.isWhitespace）
// 的文本读成 null（nil），否则交给 parseStoredConfig。
func readStoredConfig(text string) (*ClientConfig, error) {
	if !db.HasText(text) {
		return nil, nil
	}
	config, err := parseStoredConfig(text)
	if err != nil {
		return nil, err
	}
	return &config, nil
}

// parseStoredConfig FileConfigDO.FileClientConfigTypeHandler#parse：按 `@class` 的完整类名取配置类；不认识时
// 兼容老版本包路径，按最后一个 `.` 之后的类名取；都取不到时报错（读取该行的接口按系统异常）。
func parseStoredConfig(text string) (ClientConfig, error) {
	decoder := stdjson.NewDecoder(strings.NewReader(text))
	decoder.UseNumber()
	var raw map[string]any
	if err := decoder.Decode(&raw); err != nil {
		return ClientConfig{}, fmt.Errorf("文件配置 JSON 无法解析: %w", err)
	}
	typeName, _ := raw["@class"].(string)
	var class *configClass
	for i := range configClasses {
		if configClasses[i].name == typeName {
			class = &configClasses[i]
		}
	}
	if class == nil {
		simple := ""
		if index := strings.LastIndex(typeName, "."); index >= 0 {
			simple = typeName[index+1:]
		}
		for i := range configClasses {
			if simple != "" && strings.HasSuffix(configClasses[i].name, "."+simple) {
				class = &configClasses[i]
			}
		}
	}
	if class == nil {
		return ClientConfig{}, fmt.Errorf("文件配置缺少或不认识 FileClientConfig 类型")
	}
	return convertConfig(class, raw)
}

func convertConfig(class *configClass, raw map[string]any) (ClientConfig, error) {
	config := ClientConfig{class: class, values: make(map[string]any, len(class.fields))}
	for _, field := range class.fields {
		value, err := convertField(field.kind, raw[field.name])
		if err != nil {
			return ClientConfig{}, fmt.Errorf("文件配置字段 %s 无法转换: %w", field.name, err)
		}
		config.values[field.name] = value
	}
	return config, nil
}

// convertField hutool Convert（JSONUtil.toBean 的字段转换），用例来自 hutool 5.8.48 实跑（testdata/java_probe.jsonl）：
//   - String：字符串原样；数字按 JSON 原文（浮点按 Java Double#toString）；布尔转文本；对象、数组转紧凑 JSON；
//   - Integer：数字取 int 截断（整数按低 32 位）；布尔 1/0；字符串去空白后为空是 null，`0x` 开头按十六进制，
//     含 e/E 报错，其余先按 Integer#parseInt、再按 DecimalFormat 取开头的数字；对象、数组报错；
//   - Boolean：数字非 0 为 true；字符串去空白、转小写后在 hutool BooleanUtil 的真值表里为 true，否则 false。
func convertField(kind fieldKind, value any) (any, error) {
	if value == nil {
		return nil, nil
	}
	switch kind {
	case kindString:
		return convertString(value)
	case kindInt:
		return convertInt(value)
	default:
		return convertBool(value), nil
	}
}

func convertString(value any) (any, error) {
	switch v := value.(type) {
	case string:
		return v, nil
	case bool:
		return strconv.FormatBool(v), nil
	case stdjson.Number:
		// Java 先由 Jackson 读成 Map 再写回 JSON，hutool JSONUtil.toBean 再读：整数照写（-0 读成 Integer 0）；
		// 小数读成 Double、按 Double#toString 写出，hutool 把含小数点或指数的数读成 BigDecimal、转字符串用
		// BigDecimal#toString；溢出的 Double 由 Jackson 写成字符串 Infinity（output/go/jackson-file-values.vkYaDV）
		if isJSONInteger(v.String()) {
			if v.String() == "-0" {
				return "0", nil
			}
			return v.String(), nil
		}
		f, err := v.Float64()
		if math.IsInf(f, 0) {
			return json.DoubleString(f), nil
		}
		if err != nil {
			// strconv.NumError 会带上原数字；配置可能含凭据，错误只用固定分类
			return nil, errNumberFormat
		}
		if f == 0 {
			return "0.0", nil
		}
		return bigDecimalString(json.DoubleString(f)), nil
	default:
		body, err := web.Marshal(v)
		return string(body), err
	}
}

// bigDecimalString Java new BigDecimal(text).toString()，text 是 Double#toString 的输出（`123.45` 或 `1.2E-5` 这样的
// 形式）：未标度值是去掉小数点的全部数字，标度是小数位数减去指数；标度不小于 0 且调整指数不小于 -6 时用定点写法，
// 否则写成 `d.dddE±n`。
func bigDecimalString(text string) string {
	sign := ""
	if strings.HasPrefix(text, "-") {
		sign, text = "-", text[1:]
	}
	mantissa, exponentText, _ := strings.Cut(text, "E")
	exponent := 0
	if exponentText != "" {
		exponent, _ = strconv.Atoi(exponentText)
	}
	whole, fraction, _ := strings.Cut(mantissa, ".")
	digits := strings.TrimLeft(whole+fraction, "0")
	if digits == "" {
		digits = "0"
	}
	scale := len(fraction) - exponent
	adjusted := len(digits) - 1 - scale
	if scale >= 0 && adjusted >= -6 {
		if scale == 0 {
			return sign + digits
		}
		if len(digits) <= scale {
			digits = strings.Repeat("0", scale-len(digits)+1) + digits
		}
		return sign + digits[:len(digits)-scale] + "." + digits[len(digits)-scale:]
	}
	result := digits[:1]
	if len(digits) > 1 {
		result += "." + digits[1:]
	}
	if adjusted >= 0 {
		return sign + result + "E+" + strconv.Itoa(adjusted)
	}
	return sign + result + "E" + strconv.Itoa(adjusted)
}

func isJSONInteger(text string) bool {
	return !strings.ContainsAny(text, ".eE")
}

var errNumberFormat = errors.New("NumberFormatException")

func convertInt(value any) (any, error) {
	switch v := value.(type) {
	case bool:
		if v {
			return int32(1), nil
		}
		return int32(0), nil
	case stdjson.Number:
		return numberToInt(v.String())
	case string:
		text := hutoolTrim(v)
		if text == "" {
			return nil, nil
		}
		if len(text) >= 2 && strings.EqualFold(text[:2], "0x") {
			n, ok := parseJavaHexInt(text[2:])
			if !ok {
				return nil, errNumberFormat
			}
			return n, nil
		}
		if strings.ContainsAny(text, "eE") {
			return nil, errNumberFormat
		}
		if n, ok := web.ParseJavaInt(text, 32); ok {
			return int32(n), nil
		}
		return decimalFormatInt(text)
	default:
		return nil, errNumberFormat
	}
}

// numberToInt JSON 数字转 Integer：整数取低 32 位（Long/BigInteger#intValue），小数向零截断。
func numberToInt(text string) (any, error) {
	if isJSONInteger(text) {
		n, ok := new(big.Int).SetString(text, 10)
		if !ok {
			return nil, errNumberFormat
		}
		return int32(uint32(new(big.Int).And(n, big.NewInt(math.MaxUint32)).Uint64())), nil
	}
	f, err := strconv.ParseFloat(text, 64)
	if err != nil {
		return nil, errNumberFormat
	}
	return javaDoubleToInt(f), nil
}

// javaDoubleToInt Java `(int) double`：向零截断，越界取边界，NaN 为 0。
func javaDoubleToInt(f float64) int32 {
	switch {
	case math.IsNaN(f):
		return 0
	case f >= math.MaxInt32:
		return math.MaxInt32
	case f <= math.MinInt32:
		return math.MinInt32
	}
	return int32(f)
}

// parseJavaHexInt Integer.parseInt(text, 16)：可带一个正负号，数字是十六进制（含全角字母数字），超出范围失败。
func parseJavaHexInt(text string) (int32, bool) {
	negative := false
	runes := []rune(text)
	if len(runes) > 0 && (runes[0] == '+' || runes[0] == '-') {
		negative = runes[0] == '-'
		runes = runes[1:]
	}
	if len(runes) == 0 {
		return 0, false
	}
	var value int64
	for _, r := range runes {
		digit, ok := javaHexDigit(r)
		if !ok {
			return 0, false
		}
		value = value*16 + int64(digit)
		if value > 1<<31 {
			return 0, false
		}
	}
	if negative {
		value = -value
	}
	if value > math.MaxInt32 || value < math.MinInt32 {
		return 0, false
	}
	return int32(value), true
}

func javaHexDigit(r rune) (int, bool) {
	if digit, ok := web.JavaDigit(r); ok {
		return digit, true
	}
	switch {
	case r >= 'a' && r <= 'f':
		return int(r-'a') + 10, true
	case r >= 'A' && r <= 'F':
		return int(r-'A') + 10, true
	case r >= 'ａ' && r <= 'ｆ':
		return int(r-'ａ') + 10, true
	case r >= 'Ａ' && r <= 'Ｆ':
		return int(r-'Ａ') + 10, true
	}
	return 0, false
}

// decimalFormatInt hutool NumberUtil.parseNumber（NumberFormat.getInstance().parse）后取 intValue：
// 可选的 `-`，数字（可夹 `,` 分组），可选的 `.` 与小数；只取开头能解析的部分，一个数字都没有时报错。
// 整数且在 long 范围内时按 Long（intValue 取低 32 位），否则按 Double（向零截断、越界取边界）。
func decimalFormatInt(text string) (any, error) {
	runes := []rune(text)
	i := 0
	negative := false
	if i < len(runes) && runes[i] == '-' {
		negative = true
		i++
	}
	var integer, fraction strings.Builder
	digits := 0
	for ; i < len(runes); i++ {
		if runes[i] == ',' {
			continue
		}
		digit, ok := web.JavaDigit(runes[i])
		if !ok {
			break
		}
		integer.WriteByte(byte('0' + digit))
		digits++
	}
	if i < len(runes) && runes[i] == '.' {
		for i++; i < len(runes); i++ {
			digit, ok := web.JavaDigit(runes[i])
			if !ok {
				break
			}
			fraction.WriteByte(byte('0' + digit))
			digits++
		}
	}
	if digits == 0 {
		return nil, errNumberFormat
	}
	whole := integer.String()
	if whole == "" {
		whole = "0"
	}
	if strings.Trim(fraction.String(), "0") == "" {
		if n, ok := new(big.Int).SetString(whole, 10); ok && n.IsInt64() {
			value := n.Int64()
			if negative {
				value = -value
			}
			return int32(value), nil
		}
	}
	f, err := strconv.ParseFloat(whole+"."+fraction.String()+"0", 64)
	if err != nil {
		return nil, errNumberFormat
	}
	if negative {
		f = -f
	}
	return javaDoubleToInt(f), nil
}

// hutoolTrue hutool BooleanUtil.TRUE_SET。
var hutoolTrue = map[string]bool{"true": true, "yes": true, "y": true, "t": true, "ok": true, "1": true, "on": true,
	"是": true, "对": true, "真": true, "對": true, "√": true}

func convertBool(value any) any {
	switch v := value.(type) {
	case bool:
		return v
	case stdjson.Number:
		f, err := v.Float64()
		return err == nil && f != 0
	case string:
		return hutoolTrue[strings.ToLower(hutoolTrim(v))]
	default:
		return false
	}
}

// hutoolTrim hutool StrUtil.trim：去掉首尾的空白字符（CharUtil.isBlankChar）。
func hutoolTrim(text string) string {
	return strings.TrimFunc(text, isHutoolBlankChar)
}

// isHutoolBlankChar hutool CharUtil.isBlankChar：Character.isWhitespace、Character.isSpaceChar，以及 U+FEFF、
// U+202A、U+0000、U+3164、U+2800、U+200C、U+180E。
func isHutoolBlankChar(r rune) bool {
	switch r {
	case '\t', '\n', 0x0B, '\f', '\r', 0x1C, 0x1D, 0x1E, 0x1F, 0xFEFF, 0x202A, 0x0000, 0x3164, 0x2800, 0x200C, 0x180E:
		return true
	}
	return unicode.In(r, unicode.Zs, unicode.Zl, unicode.Zp)
}

// violation ValidationUtils#validate 对配置类的校验，返回第一条违规的文案（Hibernate 的违规集合没有固定顺序，
// 这里按字段声明顺序取第一条），全部通过时为空串。
func (c ClientConfig) violation() string {
	notEmpty := func(name, message string) string {
		if c.str(name) == "" {
			return message
		}
		return ""
	}
	notNull := func(name, message string) string {
		if c.values[name] == nil {
			return message
		}
		return ""
	}
	url := func(name, message string) string {
		if !web.ValidURL(c.str(name)) {
			return message
		}
		return ""
	}
	var checks []string
	switch c.class.storage {
	case enums.FileStorageDB:
		checks = []string{notEmpty("domain", "domain 不能为空"), url("domain", "domain 必须是 URL 格式")}
	case enums.FileStorageLocal:
		checks = []string{notEmpty("basePath", "基础路径不能为空"), notEmpty("domain", "domain 不能为空"),
			url("domain", "domain 必须是 URL 格式")}
	case enums.FileStorageFTP, enums.FileStorageSFTP:
		checks = []string{notEmpty("basePath", "基础路径不能为空"), notEmpty("domain", "domain 不能为空"),
			url("domain", "domain 必须是 URL 格式"), notEmpty("host", "host 不能为空"), notNull("port", "port 不能为空"),
			notEmpty("username", "用户名不能为空"), notEmpty("password", "密码不能为空")}
		if c.class.storage == enums.FileStorageFTP {
			checks = append(checks, notEmpty("mode", "连接模式不能为空"))
		}
	case enums.FileStorageS3:
		checks = []string{notNull("endpoint", "endpoint 不能为空"), url("domain", "domain 必须是 URL 格式"),
			notNull("bucket", "bucket 不能为空"), notNull("accessKey", "accessKey 不能为空"),
			notNull("accessSecret", "accessSecret 不能为空"),
			notNull("enablePathStyleAccess", "enablePathStyleAccess 不能为空"),
			notNull("enablePublicAccess", "是否公开访问不能为空")}
		// @AssertTrue isDomainValid：七牛的 endpoint 必须配置 domain
		if strings.Contains(c.str("endpoint"), "qiniucs.com") && c.str("domain") == "" {
			checks = append(checks, "domain 不能为空")
		}
	}
	for _, message := range checks {
		if message != "" {
			return message
		}
	}
	return ""
}
