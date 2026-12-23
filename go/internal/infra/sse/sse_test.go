package sse

import (
	"net/http/httptest"
	"testing"

	"github.com/gin-gonic/gin"

	framework "yudao-server-family/go/internal/framework/sse"
)

// get-config 的 websocketEnabled 取实际开关（SseController#getConfig）。
func TestGetConfigWebSocketEnabled(t *testing.T) {
	for enable, want := range map[bool]string{
		true:  `{"code":0,"data":{"sseEnabled":false,"ssePath":null,"sseHeartbeatInterval":null,"sseRetryInterval":null,"websocketEnabled":true},"msg":""}`,
		false: `{"code":0,"data":{"sseEnabled":false,"ssePath":null,"sseHeartbeatInterval":null,"sseRetryInterval":null,"websocketEnabled":false},"msg":""}`,
	} {
		recorder := httptest.NewRecorder()
		c, _ := gin.CreateTestContext(recorder)
		c.Request = httptest.NewRequest("GET", "/", nil)
		NewHandler(framework.DefaultConfig(), nil, enable).getConfig(c)
		if got := recorder.Body.String(); got != want {
			t.Errorf("开关 %v：%s", enable, got)
		}
	}
}
