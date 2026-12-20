package apilog

import "testing"

// 结尾的 `/**` 也匹配零段：文件下载不带尾斜杠的路由按 `/{configId}/get/**` 取元数据；HEAD 按 GET；
// 没有对应 `/**` 的模式照常查不到。
func TestLookupRouteZeroSegmentWildcard(t *testing.T) {
	for _, c := range []struct {
		method, pattern string
		ok              bool
	}{
		{"GET", "/admin-api/infra/file/:configId/get/*path", true},
		{"GET", "/admin-api/infra/file/:configId/get", true},
		{"HEAD", "/admin-api/infra/file/:configId/get", true},
		{"POST", "/admin-api/infra/file/:configId/get", false},
		{"GET", "/admin-api/infra/file/:configId", false},
	} {
		route, ok := LookupRoute(c.method, c.pattern)
		if ok != c.ok {
			t.Errorf("%s %s：ok=%v，期望 %v", c.method, c.pattern, ok, c.ok)
			continue
		}
		if ok && (route.Module != "管理后台 - 文件存储" || route.Name != "下载文件") {
			t.Errorf("%s %s：元数据 %+v", c.method, c.pattern, route)
		}
	}
}
