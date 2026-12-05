package web

import (
	"net/http"
	"strings"

	"github.com/gin-gonic/gin"
)

// CORS 对应 Java YudaoWebAutoConfiguration#corsFilterBean（Spring CorsFilter + DefaultCorsProcessor）：
// 允许任意来源模式、任意请求头与方法，携带凭据，不设置 Max-Age。
// 预检请求直接返回 200 空响应体；Spring 6.2 用 "," 连接多个值（HttpHeaders#toCommaDelimitedString）。
func CORS() gin.HandlerFunc {
	return func(c *gin.Context) {
		origin := c.GetHeader("Origin")
		if origin == "" || isSameOrigin(c.Request, origin) {
			c.Next()
			return
		}
		header := c.Writer.Header()
		header.Add("Vary", "Origin")
		header.Add("Vary", "Access-Control-Request-Method")
		header.Add("Vary", "Access-Control-Request-Headers")
		requestMethod := c.GetHeader("Access-Control-Request-Method")
		preflight := c.Request.Method == http.MethodOptions && requestMethod != ""
		header.Set("Access-Control-Allow-Origin", origin)
		if preflight {
			header.Set("Access-Control-Allow-Methods", requestMethod)
			if requested := splitHeaderValues(c.Request.Header.Values("Access-Control-Request-Headers")); len(requested) > 0 {
				header.Set("Access-Control-Allow-Headers", strings.Join(requested, ","))
			}
		}
		header.Set("Access-Control-Allow-Credentials", "true")
		if preflight {
			c.AbortWithStatus(http.StatusOK)
			return
		}
		c.Next()
	}
}

func splitHeaderValues(values []string) []string {
	var result []string
	for _, value := range values {
		for _, part := range strings.Split(value, ",") {
			if part = strings.TrimSpace(part); part != "" {
				result = append(result, part)
			}
		}
	}
	return result
}

// isSameOrigin Spring CorsUtils#isCorsRequest：Origin 与请求的协议、主机、端口一致时不是跨域请求。
func isSameOrigin(request *http.Request, origin string) bool {
	scheme := "http"
	if request.TLS != nil {
		scheme = "https"
	}
	return strings.EqualFold(origin, scheme+"://"+request.Host)
}
