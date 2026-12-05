package captcha

import (
	"crypto/aes"
	"crypto/rand"
	"encoding/base64"
	"fmt"
	"math"
	"math/big"
	"strconv"
	"strings"
)

const keyChars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"

// randomInt 返回 [0, n) 的随机整数。
func randomInt(n int) int {
	if n <= 0 {
		return 0
	}
	v, err := rand.Int(rand.Reader, big.NewInt(int64(n)))
	if err != nil {
		panic(fmt.Sprintf("读取随机数失败: %v", err))
	}
	return int(v.Int64())
}

// randomRange 返回 [min, max) 的随机整数；max <= min 时返回 min。
func randomRange(min, max int) int {
	if max <= min {
		return min
	}
	return min + randomInt(max-min)
}

// generateKey 对应 AJ AESUtil.getKey()：16 个字母数字字符。
func generateKey() string {
	b := make([]byte, 16)
	for i := range b {
		b[i] = keyChars[randomInt(len(keyChars))]
	}
	return string(b)
}

// encrypt AES/ECB/PKCS5Padding 后标准 Base64；key 为空白时原样返回（AJ AESUtil.aesEncrypt）。
func encrypt(plain, key string) (string, error) {
	if strings.TrimSpace(key) == "" {
		return plain, nil
	}
	block, err := aes.NewCipher([]byte(key))
	if err != nil {
		return "", fmt.Errorf("Invalid AES key length: %d bytes", len(key))
	}
	data := []byte(plain)
	pad := aes.BlockSize - len(data)%aes.BlockSize
	for i := 0; i < pad; i++ {
		data = append(data, byte(pad))
	}
	for i := 0; i < len(data); i += aes.BlockSize {
		block.Encrypt(data[i:i+aes.BlockSize], data[i:i+aes.BlockSize])
	}
	return base64.StdEncoding.EncodeToString(data), nil
}

// decrypt 解密；key 为空白时原样返回。密文为空时 ok 为 false（Java 返回 null）。
func decrypt(encrypted, key string) (plain string, ok bool, err error) {
	if strings.TrimSpace(key) == "" {
		return encrypted, true, nil
	}
	if encrypted == "" {
		return "", false, nil
	}
	block, err := aes.NewCipher([]byte(key))
	if err != nil {
		return "", false, fmt.Errorf("Invalid AES key length: %d bytes", len(key))
	}
	data, err := base64.StdEncoding.DecodeString(encrypted)
	if err != nil {
		return "", false, fmt.Errorf("Illegal base64 character: %v", err)
	}
	if len(data) == 0 || len(data)%aes.BlockSize != 0 {
		return "", false, fmt.Errorf("Input length must be multiple of 16 when decrypting with padded cipher")
	}
	for i := 0; i < len(data); i += aes.BlockSize {
		block.Decrypt(data[i:i+aes.BlockSize], data[i:i+aes.BlockSize])
	}
	pad := int(data[len(data)-1])
	if pad == 0 || pad > aes.BlockSize {
		return "", false, fmt.Errorf("Given final block not properly padded. Such issues can arise if a bad key is used during decryption.")
	}
	for _, b := range data[len(data)-pad:] {
		if int(b) != pad {
			return "", false, fmt.Errorf("Given final block not properly padded. Such issues can arise if a bad key is used during decryption.")
		}
	}
	return strings.ToValidUTF8(string(data[:len(data)-pad]), "�"), true, nil
}

// point 坐标点，对应 AJ PointVO。
type point struct {
	SecretKey string
	X, Y      int32
}

// json 对应 PointVO#toJsonString：{"secretKey":"%s","x":%d,"y":%d}。
func (p point) json() string {
	return fmt.Sprintf(`{"secretKey":"%s","x":%d,"y":%d}`, p.SecretKey, p.X, p.Y)
}

// javaDoubleInt Java Double.valueOf(s).intValue()：去掉首尾空白，向零截断，越界饱和，NaN 为 0。
func javaDoubleInt(value string) (int32, bool) {
	text := strings.TrimSpace(value)
	if n := len(text); n > 0 && strings.ContainsRune("dDfF", rune(text[n-1])) {
		text = text[:n-1]
	}
	var f float64
	switch text {
	case "NaN", "+NaN", "-NaN":
		f = math.NaN()
	case "Infinity", "+Infinity":
		f = math.Inf(1)
	case "-Infinity":
		f = math.Inf(-1)
	default:
		if text == "" || strings.IndexFunc(text, func(r rune) bool {
			return !(r >= '0' && r <= '9') && !strings.ContainsRune("+-.eE", r)
		}) >= 0 {
			return 0, false
		}
		parsed, err := strconv.ParseFloat(text, 64)
		if err != nil {
			// 超出 double 范围的字面量在 Java 里得到 ±Infinity
			if numErr, ok := err.(*strconv.NumError); ok && numErr.Err == strconv.ErrRange {
				f = parsed
			} else {
				return 0, false
			}
		} else {
			f = parsed
		}
	}
	switch {
	case math.IsNaN(f):
		return 0, true
	case f >= math.MaxInt32:
		return math.MaxInt32, true
	case f <= math.MinInt32:
		return math.MinInt32, true
	default:
		return int32(f), true
	}
}

// javaSplit Java String#split：去掉末尾的空串。
func javaSplit(text string, separator string) []string {
	parts := strings.Split(text, separator)
	for len(parts) > 1 && parts[len(parts)-1] == "" {
		parts = parts[:len(parts)-1]
	}
	if len(parts) == 1 && parts[0] == "" && text != "" {
		return nil
	}
	return parts
}

// parsePoint PointVO#parse：手写的宽松解析，格式不对时 ok 为 false（Java JsonUtil.parseObject 捕获异常后返回 null）。
func parsePoint(text string) (point, bool) {
	text = strings.Replace(text, ",{", "{", 1)
	text = strings.Replace(text, "{", "", 1)
	text = strings.Replace(text, "}", "", 1)
	text = strings.ReplaceAll(text, `"`, "")
	var p point
	var x, y *string
	for _, item := range javaSplit(text, ",") {
		parts := javaSplit(item, ":")
		if len(parts) < 2 {
			return point{}, false
		}
		value := parts[1]
		switch parts[0] {
		case "x":
			x = &value
		case "y":
			y = &value
		case "secretKey":
			p.SecretKey = value
		}
	}
	if x != nil {
		v, ok := javaDoubleInt(*x)
		if !ok {
			return point{}, false
		}
		p.X = v
	}
	if y != nil {
		v, ok := javaDoubleInt(*y)
		if !ok {
			return point{}, false
		}
		p.Y = v
	}
	return p, true
}

// parsePoints JsonUtil#parseArray：去掉第一个 [ 与 ]，按 } 拆分逐个解析；解析失败的元素 ok 为 false。
func parsePoints(text string) []optionalPoint {
	text = strings.Replace(text, "[", "", 1)
	text = strings.Replace(text, "]", "", 1)
	var result []optionalPoint
	for _, item := range javaSplit(text, "}") {
		p, ok := parsePoint(item)
		result = append(result, optionalPoint{point: p, ok: ok})
	}
	return result
}

type optionalPoint struct {
	point point
	ok    bool
}
