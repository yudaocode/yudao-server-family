package web

import (
	"errors"
	"sort"
	"time"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/exception"
)

// QueryBinder 绑定 GET 查询对象（Spring `@ModelAttribute` 数据绑定）：先逐个做类型转换并收集错误，再做 `@Valid`
// 校验。Spring 的 ServletRequestParameterPropertyValues 按参数名排序（TreeMap），所以多个字段转换失败时取参数名
// 最小的一个；没有转换错误时才看校验错误（BindException#getFieldError 取第一个）。
type QueryBinder struct {
	params     Params
	bindErrors map[string]error
	fatal      error
	validation []func() error
}

// BindQuery 为当前请求创建 QueryBinder。
func BindQuery(c *gin.Context) *QueryBinder {
	return &QueryBinder{params: ParamsOf(c), bindErrors: map[string]error{}}
}

func (b *QueryBinder) record(name string, err error) {
	if err != nil {
		// 不合法的数组下标不是 PropertyAccessException：DataBinder 不收集而直接抛出，先于所有转换错误
		if errors.Is(err, errInvalidArrayIndex) {
			if b.fatal == nil {
				b.fatal = err
			}
			return
		}
		if _, ok := b.bindErrors[name]; !ok {
			b.bindErrors[name] = err
		}
	}
}

// String String 字段。
func (b *QueryBinder) String(name string) *string {
	return b.params.PropString(name)
}

// Int Integer 字段。
func (b *QueryBinder) Int(name string) *int32 {
	value, err := b.params.PropInt(name)
	b.record(name, err)
	return value
}

// Long Long 字段。
func (b *QueryBinder) Long(name string) *int64 {
	value, err := b.params.PropLong(name)
	b.record(name, err)
	return value
}

// Bool Boolean 字段。
func (b *QueryBinder) Bool(name string) *bool {
	value, err := b.params.PropBool(name)
	b.record(name, err)
	return value
}

// TimeRange 手写模块的 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime[]` 字段，annotations 为它与
// `@Schema` 在 Java VO 上的声明顺序（规则见 Params.PropTimeRange），出错时按出错的属性名（`name` 或 `name[i]`）登记。
func (b *QueryBinder) TimeRange(name string, annotations DateTimeAnnotations) TimeRange {
	value, property, err := b.params.PropTimeRange(name, annotations)
	b.record(property, err)
	return value
}

// Time `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime` 字段，annotations 同 TimeRange。
func (b *QueryBinder) Time(name string, annotations DateTimeAnnotations) *time.Time {
	value, err := b.params.PropTime(name, annotations)
	b.record(name, err)
	return value
}

// LocalDate 代码生成的 `@Schema LocalDate` 字段（不带 `@DateTimeFormat`，规则见 Params.PropLocalDate）。
func (b *QueryBinder) LocalDate(name string) *time.Time {
	value, err := b.params.PropLocalDate(name)
	b.record(name, err)
	return value
}

// LocalDateRange 代码生成的 `@Schema @DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDate[]` 字段（规则见
// Params.PropLocalDateRange），出错时按出错的属性名（`name` 或 `name[i]`）登记。
func (b *QueryBinder) LocalDateRange(name string) TimeRange {
	value, property, err := b.params.PropLocalDateRange(name)
	b.record(property, err)
	return value
}

// DateTimeRange 代码生成的 `@Schema @DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime[]` 字段（规则见
// Params.PropDateTimeRange），出错时按出错的属性名登记；手写模块的 `LocalDateTime[]` 用 TimeRange。
func (b *QueryBinder) DateTimeRange(name string) TimeRange {
	value, property, err := b.params.PropDateTimeRange(name)
	b.record(property, err)
	return value
}

// DateRange 代码生成的自定义 javaType=Date 列 `@Schema @DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") Date[]` 字段（规则见
// Params.PropDateRange），出错时按出错的属性名登记。
func (b *QueryBinder) DateRange(name string) TimeRange {
	value, property, err := b.params.PropDateRange(name)
	b.record(property, err)
	return value
}

// Page 继承的 PageParam：转换失败按绑定错误记录；validate 为 true（接口参数带 @Valid/@Validated）时登记校验。
func (b *QueryBinder) Page(validate bool) PageParam {
	page := PageParam{PageNo: 1, PageSize: 10}
	no, errNo := b.params.pageField("pageNo", false, "", "", 0, "")
	b.record("pageNo", errNo)
	size, errSize := b.params.pageField("pageSize", false, "", "", 0, "")
	b.record("pageSize", errSize)
	if no != nil {
		page.PageNo = *no
	}
	if size != nil {
		page.PageSize = *size
	}
	page.noNull = no == nil && errNo == nil && len(b.params.All("pageNo")) > 0
	page.sizeNull = size == nil && errSize == nil && len(b.params.All("pageSize")) > 0
	if validate {
		b.Validate(func() error {
			_, err := b.params.PageParam(true)
			return err
		})
	}
	return page
}

// Validate 登记一条校验，在全部转换成功后按登记顺序执行。
func (b *QueryBinder) Validate(check func() error) {
	b.validation = append(b.validation, check)
}

// Err 第一个绑定错误（按参数名排序），没有时执行校验。
func (b *QueryBinder) Err() error {
	if b.fatal != nil {
		return b.fatal
	}
	if len(b.bindErrors) > 0 {
		names := make([]string, 0, len(b.bindErrors))
		for name := range b.bindErrors {
			names = append(names, name)
		}
		sort.Strings(names)
		return b.bindErrors[names[0]]
	}
	for _, check := range b.validation {
		if err := check(); err != nil {
			return err
		}
	}
	return nil
}

// InvalidParam 供 Validate 的校验函数返回 `请求参数不正确:文案`。
func InvalidParam(message string) error {
	return exception.InvalidParam(message)
}

// UTF16Length Java String#length：按 UTF-16 码元计数，供 @Size/@Length 的手写校验使用。
func UTF16Length(text string) int {
	return utf16Length(text)
}
