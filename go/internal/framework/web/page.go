package web

import (
	"errors"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/exception"
)

// PageSizeNone Java PageParam.PAGE_SIZE_NONE：不分页、查全部（导出接口在校验分页参数后设置）。
const PageSizeNone = -1

// PageParam Java PageParam：pageNo 从 1 开始，pageSize 默认 10。
type PageParam struct {
	PageNo   int
	PageSize int
	// noNull、sizeNull 请求显式传了空值（如 `pageNo=`），Spring 绑定为 null；只有不做 @Valid 校验的接口会走到分页
	noNull, sizeNull bool
}

// errPageParamNull 分页参数为 null 时 MyBatisUtils#buildPage 拆箱 NPE（系统异常）。
var errPageParamNull = errors.New("分页参数为 null（MyBatisUtils#buildPage 拆箱 NPE）")

// PageResult Java PageResult。Java 的字段顺序是 total、list，JSON 对象不要求顺序。
type PageResult[T any] struct {
	List  []T  `json:"list"`
	Total Long `json:"total"`
}

// EmptyPage 空分页结果（list 为 []）。
func EmptyPage[T any]() PageResult[T] {
	return PageResult[T]{List: []T{}}
}

// MapPage 转换分页结果的元素，空列表输出 []。
func MapPage[S, T any](total int64, rows []S, convert func(S) T) PageResult[T] {
	list := make([]T, 0, len(rows))
	for _, row := range rows {
		list = append(list, convert(row))
	}
	return PageResult[T]{List: list, Total: Long(total)}
}

// MapList 转换列表，空列表输出 []。
func MapList[S, T any](rows []S, convert func(S) T) []T {
	list := make([]T, 0, len(rows))
	for _, row := range rows {
		list = append(list, convert(row))
	}
	return list
}

// PageParam 绑定查询对象继承的 PageParam：参数缺省 1/10；validate 为 true 时按 `@Valid` 校验（传了空串按 null
// 触发 @NotNull，最小值 1，pageSize 最大 200）。Java 接口参数没有 @Valid 时（如角色分页）只做类型转换。
func (p Params) PageParam(validate bool) (PageParam, error) {
	page := PageParam{PageNo: 1, PageSize: 10}
	no, err := p.pageField("pageNo", validate, "页码不能为空", "页码最小值为 1", 0, "")
	if err != nil {
		return page, err
	}
	size, err := p.pageField("pageSize", validate, "每页条数不能为空", "每页条数最小值为 1", 200, "每页条数最大值为 200")
	if err != nil {
		return page, err
	}
	if no != nil {
		page.PageNo = *no
	}
	if size != nil {
		page.PageSize = *size
	}
	return page, nil
}

// pageField 返回 nil 表示用默认值。未校验时传了空串得到 null，MyBatis-Plus 分页按 null 处理为默认值之外的情形
// 不常见，这里按缺省处理。
func (p Params) pageField(name string, validate bool, notNull, minMessage string, maxValue int, maxMessage string) (*int, error) {
	if len(p.All(name)) == 0 {
		return nil, nil
	}
	value, err := p.PropInt(name)
	if err != nil {
		return nil, err
	}
	if value == nil {
		if validate {
			return nil, exception.InvalidParam(notNull)
		}
		return nil, nil
	}
	n := int(*value)
	if validate {
		if n < 1 {
			return nil, exception.InvalidParam(minMessage)
		}
		if maxValue > 0 && n > maxValue {
			return nil, exception.InvalidParam(maxMessage)
		}
	}
	return &n, nil
}

// Paginate 执行分页查询，对应 MyBatis-Plus 分页插件 + BaseMapperX#selectPage：先 COUNT，为 0 时不查列表；
// PageSizeNone 时查全部、总数取列表长度。pageNo 小于 1 时偏移按 0；pageSize 为 0 时列表为空。
// 以下只有不做 @Valid 校验的接口（RoleController#getRolePage）会遇到：pageSize 为 null，或不是 PageSizeNone 时 pageNo
// 为 null，按系统异常（buildPage 拆箱 NPE）；pageSize 为其它负数时分页插件不统计总数、不加 LIMIT，查全部、总数为 0。
// query 每次调用返回一个新的、已经加好条件的查询（GORM 的 Count 会改写语句，不能复用同一个），order 追加排序，
// dst 为结果切片指针。
func Paginate(query func() *gorm.DB, order string, page PageParam, dst any) (int64, error) {
	if page.PageSize == PageSizeNone && !page.sizeNull {
		result := query().Order(order).Find(dst)
		return result.RowsAffected, result.Error
	}
	if page.sizeNull || page.noNull {
		return 0, errPageParamNull
	}
	if page.PageSize < 0 {
		return 0, query().Order(order).Find(dst).Error
	}
	var total int64
	if err := query().Count(&total).Error; err != nil {
		return 0, err
	}
	if total == 0 || page.PageSize <= 0 {
		return total, nil
	}
	offset := 0
	if page.PageNo > 0 {
		offset = (page.PageNo - 1) * page.PageSize
	}
	return total, query().Order(order).Offset(offset).Limit(page.PageSize).Find(dst).Error
}
