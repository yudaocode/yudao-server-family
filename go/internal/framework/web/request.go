package web

import (
	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/operatelog"
)

// Operator 当前请求的登录用户编号，作为审计字段 creator、updater 的值（DefaultDBFieldHandler 取
// SecurityFrameworkUtils.getLoginUserId()）；匿名时为 nil。
func Operator(c *gin.Context) *int64 {
	if user := LoginUser(c); user != nil {
		id := user.ID
		return &id
	}
	return nil
}

// OperateRequest 操作日志的操作人与请求信息（LogRecordServiceImpl#fillUserFields、fillRequestFields）。
func OperateRequest(c *gin.Context) operatelog.Request {
	request := operatelog.Request{
		Method:    c.Request.Method,
		URL:       c.Request.URL.Path,
		UserIP:    ClientIP(c),
		UserAgent: UserAgent(c),
	}
	if user := LoginUser(c); user != nil {
		request.UserID = user.ID
		request.UserType = user.UserType
	}
	return request
}

// ID 读取必填的 `@RequestParam("id") Long id`。
func ID(c *gin.Context) (int64, error) {
	return ParamsOf(c).RequiredLong("id")
}

// IDs 读取必填的 `@RequestParam("ids") List<Long> ids`；null 成员（如 `ids=1,,2`）由调用方按接口的 Java 结果处理。
func IDs(c *gin.Context) (LongList, error) {
	return ParamsOf(c).RequiredLongList("ids")
}
