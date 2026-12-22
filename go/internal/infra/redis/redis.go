// Package redis 管理后台 - Redis 监控（Java RedisController、RedisConvert、RedisMonitorRespVO）。
package redis

import (
	"bytes"
	"errors"
	"net/http"
	"strconv"
	"strings"

	"github.com/gin-gonic/gin"
	goredis "github.com/redis/go-redis/v9"

	"yudao-server-family/go/internal/framework/common/util/properties"
	"yudao-server-family/go/internal/framework/web"
)

// Handler 读取 INFO、DBSIZE、INFO commandstats。
type Handler struct {
	client *goredis.Client
}

// NewHandler 创建处理器。
func NewHandler(client *goredis.Client) *Handler {
	return &Handler{client: client}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/infra/redis/get-monitor-info", web.RequirePermission("infra:redis:get-monitor-info"), h.getMonitorInfo, web.Result[RedisMonitorRespVO]())
}

// RedisMonitorRespVO 管理后台 - Redis 监控信息 Response VO。info 是 Properties：键值都是字符串，
// 按底层 ConcurrentHashMap 的遍历顺序输出（common/util/properties）。
type RedisMonitorRespVO struct {
	Info         orderedProperties `json:"info"`
	DBSize       web.Long          `json:"dbSize"`
	CommandStats []CommandStat     `json:"commandStats"`
}

// CommandStat Redis 命令统计结果。
type CommandStat struct {
	Command string   `json:"command"`
	Calls   web.Long `json:"calls"`
	Usec    web.Long `json:"usec"`
}

type orderedProperties []properties.Entry

func (p orderedProperties) MarshalJSON() ([]byte, error) {
	var b bytes.Buffer
	b.WriteByte('{')
	for i, entry := range p {
		if i > 0 {
			b.WriteByte(',')
		}
		key, err := web.Marshal(entry.Key)
		if err != nil {
			return nil, err
		}
		value, err := web.Marshal(entry.Value)
		if err != nil {
			return nil, err
		}
		b.Write(key)
		b.WriteByte(':')
		b.Write(value)
	}
	b.WriteByte('}')
	return b.Bytes(), nil
}

// getMonitorInfo 依次执行 INFO、DBSIZE、INFO commandstats（Spring Data Redis 把 INFO 的文本按 Properties#load 解析），
// 任何一步失败按系统异常。
func (h *Handler) getMonitorInfo(c *gin.Context) {
	if err := web.Authorize(c); err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.monitorInfo(c)
	web.Respond(c, resp, err)
}

func (h *Handler) monitorInfo(c *gin.Context) (*RedisMonitorRespVO, error) {
	ctx := c.Request.Context()
	infoText, err := h.client.Info(ctx).Result()
	if err != nil {
		return nil, err
	}
	info, err := properties.Load(infoText)
	if err != nil {
		return nil, err
	}
	dbSize, err := h.client.DBSize(ctx).Result()
	if err != nil {
		return nil, err
	}
	statsText, err := h.client.Info(ctx, "commandstats").Result()
	if err != nil {
		return nil, err
	}
	stats, err := properties.Load(statsText)
	if err != nil {
		return nil, err
	}
	commandStats, err := buildCommandStats(stats)
	if err != nil {
		return nil, err
	}
	return &RedisMonitorRespVO{Info: info, DBSize: web.Long(dbSize), CommandStats: commandStats}, nil
}

// buildCommandStats RedisConvert#build：按 Properties 的遍历顺序，command 取键里 `cmdstat_` 之后的部分（没有时为空串），
// calls、usec 取值里 `calls=`、`usec=` 到其后第一个逗号之间的文本按 Long#valueOf 解析；取不到或不是整数时
// NumberFormatException，按系统异常。
func buildCommandStats(stats []properties.Entry) ([]CommandStat, error) {
	result := make([]CommandStat, 0, len(stats))
	for _, entry := range stats {
		calls, err := longValueOf(subBetween(entry.Value, "calls=", ","))
		if err != nil {
			return nil, err
		}
		usec, err := longValueOf(subBetween(entry.Value, "usec=", ","))
		if err != nil {
			return nil, err
		}
		result = append(result, CommandStat{Command: subAfter(entry.Key, "cmdstat_"), Calls: web.Long(calls), Usec: web.Long(usec)})
	}
	return result, nil
}

// subAfter hutool StrUtil#subAfter(str, separator, false)：第一次出现之后的部分，找不到为空串。（hutool 另判
// 「分隔符位于最后一个字符」，只对单字符分隔符有意义，这里的分隔符有 8 个字符。）
func subAfter(text, separator string) string {
	pos := strings.Index(text, separator)
	if pos < 0 {
		return ""
	}
	return text[pos+len(separator):]
}

// subBetween hutool StrUtil#subBetween：before 第一次出现之后、到其后第一个 after 之前；任一找不到为 nil。
func subBetween(text, before, after string) *string {
	start := strings.Index(text, before)
	if start < 0 {
		return nil
	}
	rest := text[start+len(before):]
	end := strings.Index(rest, after)
	if end < 0 {
		return nil
	}
	value := rest[:end]
	return &value
}

var errNullNumber = errors.New(`NumberFormatException: Cannot parse null string: null`)

// longValueOf Long#valueOf(String)：可带 +、- 号的十进制，溢出或含其它字符时 NumberFormatException。Java 的
// Character#digit 还接受其它文字的数字，Redis 的统计只有 ASCII 数字，不处理。
func longValueOf(text *string) (int64, error) {
	if text == nil {
		return 0, errNullNumber
	}
	value, err := strconv.ParseInt(*text, 10, 64)
	if err != nil {
		return 0, errors.New(`NumberFormatException: For input string: "` + *text + `"`)
	}
	return value, nil
}
