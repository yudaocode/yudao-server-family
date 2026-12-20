package web

import (
	"errors"
	"net/url"
	"strings"
	"testing"

	"yudao-server-family/go/internal/framework/common/exception"
)

// TestRangeIndexedElements Spring DataBinder 对 `name[下标]` 的处理（Java 9be291b8 双库实跑，e2e
// test_time_range_converts_every_element、test_index_beyond_auto_grow_limit、test_index_parsed_by_integer_parse_int）：
// 每个下标都转换；下标按 Integer#parseInt（前导零、正号、引号照常），负数、非整数、超出 int 为系统异常；
// 下标 ≥ 256 时先转换（不合法为参数错误），转换成功后为系统异常。
func TestRangeIndexedElements(t *testing.T) {
	const start, early = "2000-01-01 00:00:00", "2000-01-02 00:00:00"
	bind := func(query url.Values) (TimeRange, error) {
		binder := &QueryBinder{params: Params{query: query}, bindErrors: map[string]error{}}
		value := binder.TimeRange("createTime", FormatThenSchema)
		return value, binder.Err()
	}
	// 第三个下标同样转换
	_, err := bind(url.Values{"createTime[0]": {start}, "createTime[1]": {early}, "createTime[2]": {"bad"}})
	var service *exception.ServiceError
	if !errors.As(err, &service) || !strings.Contains(service.Msg, "for property 'createTime[2]'") ||
		!strings.Contains(service.Msg, "[@org.springframework.format.annotation.DateTimeFormat @io.swagger.v3.oas.annotations.media.Schema java.time.LocalDateTime]") {
		t.Fatalf("下标 2 不合法应 400: %v", err)
	}
	// 下标 255 照常；合法的第三项不影响前两项
	value, err := bind(url.Values{"createTime[0]": {start}, "createTime[255]": {early}, "createTime[2]": {start}})
	if err != nil || value[0] == nil || value[1] != nil {
		t.Fatalf("下标 255: %v %v", value, err)
	}
	// 前导零、正号、引号都是下标 1；同一下标按参数名排序后者覆盖
	for _, key := range []string{"createTime[01]", "createTime[+1]", "createTime['1']", `createTime["1"]`, "createTime[１]"} {
		value, err := bind(url.Values{"createTime[0]": {start}, key: {early}})
		if err != nil || value[1] == nil || value[1].Day() != 2 {
			t.Fatalf("%s 应绑定到下标 1: %v %v", key, value, err)
		}
	}
	// 系统异常：负数（值不合法也一样）、非整数、超出 int、带空白、≥ 256 且值合法（含空串）
	for _, query := range []url.Values{
		{"createTime[-1]": {start}}, {"createTime[-1]": {"bad"}}, {"createTime[x]": {start}},
		{"createTime[2147483648]": {"bad"}}, {"createTime[ 1]": {start}}, {"createTime['']": {start}},
		{"createTime[256]": {start}}, {"createTime[256]": {""}},
		// 先出现的转换错误不改变结果
		{"createTime": {"bad"}, "createTime[-1]": {start}},
	} {
		_, err := bind(query)
		if !errors.Is(err, errInvalidArrayIndex) || errors.As(err, &service) {
			t.Fatalf("%v 应为系统异常: %v", query, err)
		}
	}
	// ≥ 256 而值不合法：转换在前，参数错误
	_, err = bind(url.Values{"createTime[300]": {"bad"}})
	if !errors.As(err, &service) || !strings.Contains(service.Msg, "for property 'createTime[300]'") ||
		!strings.Contains(service.Msg, "for value [bad]") {
		t.Fatalf("下标 300 的非法值应 400: %v", err)
	}
	// 生成代码的 LocalDate[] 同样处理
	if _, _, err := (Params{query: url.Values{"birthday[-1]": {"2000-01-02"}}}).PropLocalDateRange("birthday"); !errors.Is(err, errInvalidArrayIndex) {
		t.Fatalf("LocalDate[] 负下标: %v", err)
	}
	if got, _, err := (Params{query: url.Values{"birthday[1]": {"2000-01-02"}, "birthday[7]": {"2000-01-03"}}}).PropLocalDateRange("birthday"); err != nil || got[1] == nil || got[0] != nil {
		t.Fatalf("LocalDate[] 下标: %v %v", got, err)
	}
}
