package web

import (
	"bytes"
	"encoding/json"
	"strconv"
	"time"
)

// jsSafeInteger 是 JavaScript 能精确表示的最大整数 2^53-1。
const jsSafeInteger = 9007199254740991

// Long 对应 Java Long 的 JSON 线格式（yudao NumberSerializer）：
// 严格落在 ±(2^53-1) 之间输出数字，等于边界或超出时输出字符串。
type Long int64

func (v Long) MarshalJSON() ([]byte, error) {
	n := int64(v)
	if n > -jsSafeInteger && n < jsSafeInteger {
		return strconv.AppendInt(nil, n, 10), nil
	}
	return []byte(`"` + strconv.FormatInt(n, 10) + `"`), nil
}

// LongPtr 把可空编号转成可空 Long。
func LongPtr(v *int64) *Long {
	if v == nil {
		return nil
	}
	l := Long(*v)
	return &l
}

// Time 对应 Java LocalDateTime 的 JSON 线格式（TimestampLocalDateTimeSerializer）：毫秒时间戳。
// 数据库里不带时区的 datetime 由连接配置的时区解析成 time.Time，这里只取绝对时刻。
type Time time.Time

func (t Time) MarshalJSON() ([]byte, error) {
	return strconv.AppendInt(nil, time.Time(t).UnixMilli(), 10), nil
}

// TimePtr 把可空时间转成可空 Time。
func TimePtr(t *time.Time) *Time {
	if t == nil {
		return nil
	}
	v := Time(*t)
	return &v
}

// Marshal 按 Jackson 默认输出 JSON：不转义 HTML 字符，末尾不带换行。
func Marshal(value any) ([]byte, error) {
	var buf bytes.Buffer
	encoder := json.NewEncoder(&buf)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(value); err != nil {
		return nil, err
	}
	return bytes.TrimRight(buf.Bytes(), "\n"), nil
}
