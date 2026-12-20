// Package protection 对应 Java yudao-spring-boot-starter-protection 的公共部分：限流（ratelimiter）、幂等（idempotent）
// 共用的 Key 解析上下文与方法参数拼接。
//
// Go 没有 AOP，注解换成选项值，由处理函数在业务逻辑之前显式调用（限流 Check、幂等 Run）。
// lock4j、signature、desensitize、encrypt、xss 按需再做，首版不提供。
package protection

import (
	"crypto/md5"
	"encoding/hex"
	"fmt"
	"io"
	"mime/multipart"
	"net"
	"net/http"
	"os"
	"reflect"
	"slices"
	"strconv"
	"strings"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/web"
)

// KeyContext 解析 Key 所需的调用信息，对应 Java 的 JoinPoint 加上 WebFrameworkUtils、ServletUtils 取到的请求信息。
//
// Method 对应 joinPoint.getSignature().toString()：同一个方法必须始终给同一个字符串，建议「包.类型.方法」。
// Args 是参与 Key 的方法实参。未登录、没有请求时 LoginUserID、LoginUserType、ClientIP 为 nil，拼进 Key 时与 Java 一样是 null。
type KeyContext struct {
	Method        string
	Args          []any
	LoginUserID   *int64
	LoginUserType *int
	ClientIP      *string
}

// FromGin 用当前请求的登录用户与客户端 IP 填好 KeyContext。
func FromGin(c *gin.Context, method string, args ...any) KeyContext {
	ctx := KeyContext{Method: method, Args: args}
	if c == nil {
		return ctx
	}
	if user := web.LoginUser(c); user != nil {
		id, userType := user.ID, user.UserType
		ctx.LoginUserID, ctx.LoginUserType = &id, &userType
	}
	if c.Request != nil {
		ip := web.ClientIP(c)
		ctx.ClientIP = &ip
	}
	return ctx
}

// MD5 对应 Hutool SecureUtil.md5：UTF-8 字节的 MD5，小写十六进制。
func MD5(text string) string {
	sum := md5.Sum([]byte(text))
	return hex.EncodeToString(sum[:])
}

// UserPart 用户编号 + 用户类型的拼接（Java 的 Long、Integer 字符串拼接，null 为 "null"）。
func (k KeyContext) UserPart() string {
	return nullableInt64(k.LoginUserID) + nullableInt(k.LoginUserType)
}

// ClientIPPart 客户端 IP，没有请求时为 "null"。
func (k KeyContext) ClientIPPart() string {
	if k.ClientIP == nil {
		return "null"
	}
	return *k.ClientIP
}

// JoinArgs 对应 Java StrUtils#joinMethodArgs：用 `,` 连接各实参的字符串形式；nil 为空串，
// 请求、响应、上传文件这类参数为空串（Java 排除 javax/jakarta.servlet、org.springframework.web 包的类型）。
//
// 取值尽量贴近 Java toString：布尔 true/false，切片 `[a, b]`，映射 `{k=v}`，指针取所指的值；
// 实现了 fmt.Stringer 的用 String()，其余结构体用 `类型名{字段:值 ...}`，保证同一参数每次得到同一个 Key。
func JoinArgs(args []any) string {
	parts := make([]string, len(args))
	for i, arg := range args {
		parts[i] = argString(arg)
	}
	return strings.Join(parts, ",")
}

func argString(arg any) string {
	if arg == nil || excludedArg(arg) {
		return ""
	}
	value := reflect.ValueOf(arg)
	if value.Kind() == reflect.Pointer && value.IsNil() {
		return ""
	}
	return stringify(value)
}

// excludedArg Servlet、Spring Web 对象的对应：gin 上下文、HTTP 请求与响应、上传文件、读写流。
func excludedArg(arg any) bool {
	switch arg.(type) {
	case *gin.Context, *http.Request, http.ResponseWriter, *multipart.FileHeader, multipart.File, io.Reader, io.Writer:
		return true
	}
	return false
}

var stringerType = reflect.TypeFor[fmt.Stringer]()

func stringify(value reflect.Value) string {
	if !value.IsValid() {
		return "null"
	}
	if value.Type().Implements(stringerType) && (value.Kind() != reflect.Pointer || !value.IsNil()) {
		return value.Interface().(fmt.Stringer).String()
	}
	switch value.Kind() {
	case reflect.Pointer, reflect.Interface:
		if value.IsNil() {
			return "null"
		}
		return stringify(value.Elem())
	case reflect.Bool:
		return strconv.FormatBool(value.Bool())
	case reflect.Int, reflect.Int8, reflect.Int16, reflect.Int32, reflect.Int64:
		return strconv.FormatInt(value.Int(), 10)
	case reflect.Uint, reflect.Uint8, reflect.Uint16, reflect.Uint32, reflect.Uint64, reflect.Uintptr:
		return strconv.FormatUint(value.Uint(), 10)
	case reflect.Float32, reflect.Float64:
		return strconv.FormatFloat(value.Float(), 'g', -1, 64)
	case reflect.String:
		return value.String()
	case reflect.Slice, reflect.Array:
		if value.Kind() == reflect.Slice && value.IsNil() {
			return "null"
		}
		items := make([]string, value.Len())
		for i := range items {
			items[i] = stringify(value.Index(i))
		}
		return "[" + strings.Join(items, ", ") + "]"
	case reflect.Map:
		if value.IsNil() {
			return "null"
		}
		items := make([]string, 0, value.Len())
		for _, key := range value.MapKeys() {
			items = append(items, stringify(key)+"="+stringify(value.MapIndex(key)))
		}
		// 映射无序：排序后拼接，同一映射每次得到同一个 Key
		slices.Sort(items)
		return "{" + strings.Join(items, ", ") + "}"
	case reflect.Struct:
		var b strings.Builder
		b.WriteString(value.Type().Name())
		b.WriteByte('{')
		first := true
		for i := range value.NumField() {
			field := value.Type().Field(i)
			if !field.IsExported() {
				continue
			}
			if !first {
				b.WriteString(", ")
			}
			first = false
			b.WriteString(field.Name)
			b.WriteByte('=')
			b.WriteString(stringify(value.Field(i)))
		}
		b.WriteByte('}')
		return b.String()
	default:
		return fmt.Sprint(value.Interface())
	}
}

// HostAddress 本机主机名解析出的第一个地址（Java InetAddress.getLocalHost().getHostAddress()），解析不了时为 127.0.0.1。
func HostAddress() string {
	host, err := os.Hostname()
	if err != nil {
		return "127.0.0.1"
	}
	addresses, err := net.LookupHost(host)
	if err != nil || len(addresses) == 0 {
		return "127.0.0.1"
	}
	return addresses[0]
}

func nullableInt64(v *int64) string {
	if v == nil {
		return "null"
	}
	return strconv.FormatInt(*v, 10)
}

func nullableInt(v *int) string {
	if v == nil {
		return "null"
	}
	return strconv.Itoa(*v)
}
