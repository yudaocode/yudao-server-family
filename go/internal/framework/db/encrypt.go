package db

import (
	"crypto/aes"
	"crypto/cipher"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"regexp"
)

// DefaultEncryptorPassword Java application.yaml 的 mybatis-plus.encryptor.password。
const DefaultEncryptorPassword = "XDV71a+xqStEA3WH"

// Encryptor 字段加密（Java EncryptTypeHandler：hutool 5.8.48 SecureUtil.aes(密钥字节)，即 AES/ECB/PKCS5Padding）。
// 写入为标准 Base64；读取按 hutool SecureUtil.decode 先认十六进制、否则按 hutool 的宽松 Base64 解码。
type Encryptor struct {
	block cipher.Block
}

// NewEncryptor 用密钥的 UTF-8 字节作 AES 密钥，长度只能是 16、24、32 字节。Java 在第一次读写加密字段时才构造，
// 长度不对时那次读写报错；Go 在启动时检查。
func NewEncryptor(password string) (*Encryptor, error) {
	if password == "" {
		return nil, errors.New("字段加密的密钥不能为空")
	}
	block, err := aes.NewCipher([]byte(password))
	if err != nil {
		return nil, fmt.Errorf("字段加密的密钥只能是 16、24、32 字节：%w", err)
	}
	return &Encryptor{block: block}, nil
}

// EncryptBase64 AES#encryptBase64：PKCS5 填充后逐块加密，标准 Base64（带 `=`）。
func (e *Encryptor) EncryptBase64(plain string) string {
	size := e.block.BlockSize()
	padding := size - len(plain)%size
	data := make([]byte, len(plain)+padding)
	copy(data, plain)
	for i := len(plain); i < len(data); i++ {
		data[i] = byte(padding)
	}
	for i := 0; i < len(data); i += size {
		e.block.Encrypt(data[i:i+size], data[i:i+size])
	}
	return base64.StdEncoding.EncodeToString(data)
}

var hexPattern = regexp.MustCompile(`^[a-fA-F0-9]+$`)

// DecryptStr AES#decryptStr：全是十六进制字符时按十六进制（奇数位前补 0），否则按 hutool Base64Decoder；
// 解密结果按 UTF-8 解释。密文不合法、填充错误时报错（Java 抛 CryptoException 等，按系统异常处理）。
func (e *Encryptor) DecryptStr(value string) (string, error) {
	var data []byte
	if hexPattern.MatchString(value) {
		if len(value)%2 == 1 {
			value = "0" + value
		}
		decoded, err := hex.DecodeString(value)
		if err != nil {
			return "", err
		}
		data = decoded
	} else {
		decoded, err := hutoolBase64Decode([]byte(value))
		if err != nil {
			return "", err
		}
		data = decoded
	}
	if len(data) == 0 {
		return "", nil
	}
	size := e.block.BlockSize()
	if len(data)%size != 0 {
		return "", errors.New("密文长度不是 AES 块大小的整数倍")
	}
	plain := make([]byte, len(data))
	for i := 0; i < len(data); i += size {
		e.block.Decrypt(plain[i:i+size], data[i:i+size])
	}
	padding := int(plain[len(plain)-1])
	if padding == 0 || padding > size {
		return "", errors.New("密文的 PKCS5 填充不正确")
	}
	for _, b := range plain[len(plain)-padding:] {
		if int(b) != padding {
			return "", errors.New("密文的 PKCS5 填充不正确")
		}
	}
	return string(plain[:len(plain)-padding]), nil
}

// hutoolDecodeTable hutool Base64Decoder.DECODE_TABLE：同时认标准与 URL 安全字母表，`=` 为 -2，其它为 -1；
// 只覆盖到 'z'（0x7a）。
var hutoolDecodeTable = func() [0x7b]int8 {
	var table [0x7b]int8
	for i := range table {
		table[i] = -1
	}
	const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
	for i := 0; i < len(alphabet); i++ {
		table[alphabet[i]] = int8(i)
	}
	table['+'], table['-'] = 62, 62
	table['/'], table['_'] = 63, 63
	table['='] = -2
	return table
}()

const hutoolPadding = -2

// hutoolBase64Decode hutool 5.8.48 Base64Decoder#decode：跳过表外与 `=` 等无效字节（Java 的负字节即 0x80 以上），
// 每 4 个有效字符一组，不足时按填充处理；0x7b 到 0x7f 的字节超出解码表，Java 抛 ArrayIndexOutOfBoundsException。
func hutoolBase64Decode(in []byte) ([]byte, error) {
	if len(in) == 0 {
		return in, nil
	}
	pos := 0
	next := func() (int8, error) {
		for pos < len(in) {
			b := in[pos]
			pos++
			if b < 0x80 {
				if int(b) >= len(hutoolDecodeTable) {
					return 0, fmt.Errorf("Base64 解码表不含字节 0x%02x", b)
				}
				if decoded := hutoolDecodeTable[b]; decoded > -1 {
					return decoded, nil
				}
			}
		}
		return hutoolPadding, nil
	}
	out := make([]byte, 0, len(in)*3/4)
	for pos < len(in) {
		var s [4]int8
		for i := range s {
			value, err := next()
			if err != nil {
				return nil, err
			}
			s[i] = value
		}
		if s[1] != hutoolPadding {
			out = append(out, byte(s[0])<<2|byte(s[1])>>4)
		}
		if s[2] != hutoolPadding {
			out = append(out, byte(s[1]&0xf)<<4|byte(s[2])>>2)
		}
		if s[3] != hutoolPadding {
			out = append(out, byte(s[2]&3)<<6|byte(s[3]))
		}
	}
	return out, nil
}
