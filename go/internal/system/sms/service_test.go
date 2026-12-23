package sms

import (
	"context"
	"errors"
	"fmt"
	"sync"
	"testing"
	"time"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/common/util/json"
	"yudao-server-family/go/internal/framework/db/dbtest"
	"yudao-server-family/go/internal/system/model"
)

func parseJSON(t *testing.T, text string) json.Value {
	t.Helper()
	value, err := json.Parse([]byte(text), 0)
	if err != nil {
		t.Fatalf("解析 %s：%v", text, err)
	}
	return value
}

func TestBuildTemplateParams(t *testing.T) {
	params := func(text string) *model.SmsTemplate {
		return &model.SmsTemplate{ID: 7, Code: "c", Params: &text}
	}
	// 按模板的参数名顺序取值，重复的参数名重复出现
	got, err := buildTemplateParams(params(`["b","a","b"]`), parseJSON(t, `{"a":1,"b":"x","c":null}`))
	if err != nil {
		t.Fatal(err)
	}
	var keys []string
	for _, item := range got {
		keys = append(keys, item.Key+"="+item.Value.JavaString())
	}
	if fmt.Sprint(keys) != "[b=x a=1 b=x]" {
		t.Fatalf("参数 %v", keys)
	}
	// 值为 null 或缺键：1_002_013_001
	for _, input := range []string{`{"a":1}`, `{"a":1,"b":null}`} {
		_, err = buildTemplateParams(params(`["a","b"]`), parseJSON(t, input))
		var service *exception.ServiceError
		if !errors.As(err, &service) || service.Code != 1_002_013_001 || service.Msg != "模板参数(b)缺失" {
			t.Fatalf("%s：%v", input, err)
		}
	}
	// templateParams 为 null：模板没有参数时照常，有参数时系统异常（Java 空指针）
	if got, err = buildTemplateParams(params(`[]`), json.Value{}); err != nil || len(got) != 0 {
		t.Fatalf("无参数：%v %v", got, err)
	}
	_, err = buildTemplateParams(params(`["a"]`), json.Value{})
	var service *exception.ServiceError
	if err == nil || errors.As(err, &service) {
		t.Fatalf("templateParams 为 null：%v", err)
	}
}

func TestSameDay(t *testing.T) {
	shanghai := time.FixedZone("CST", 8*3600)
	now := time.Date(2026, 12, 5, 0, 30, 0, 0, shanghai)
	if !sameDay(time.Date(2026, 12, 4, 16, 0, 0, 0, time.UTC), now) { // 上海 12-05 00:00
		t.Fatal("按 now 的时区比较日期")
	}
	if sameDay(time.Date(2026, 12, 4, 15, 59, 59, 0, time.UTC), now) {
		t.Fatal("上海 12-04 23:59:59 不是当天")
	}
}

func TestRootCauseMessage(t *testing.T) {
	wrapped := fmt.Errorf("外层：%w", illegalArgument("格式不正确"))
	if got := rootCauseMessage(wrapped); got != "IllegalArgumentException: 格式不正确" {
		t.Fatalf("%q", got)
	}
	if got := rootCauseMessage(errors.New("连接失败")); got != "连接失败" {
		t.Fatalf("%q", got)
	}
}

// 认证验证码模板的日志读出时遮蔽：参数与正文里的验证码都换成 ******；其它模板原样；没有 code 参数时不变。
func TestMaskStoredCode(t *testing.T) {
	params := parseJSON(t, `{"code":"123456","x":1}`)
	gotParams, gotContent := maskStoredCode("admin-sms-login", params, "您的验证码是123456，123456 十分钟内有效")
	if gotParams.JSON() != `{"code":"******","x":1}` || gotContent != "您的验证码是******，****** 十分钟内有效" {
		t.Errorf("got %s %q", gotParams.JSON(), gotContent)
	}
	if params.JSON() != `{"code":"123456","x":1}` {
		t.Error("不应修改入参")
	}
	// 历史数据里的数字验证码
	gotParams, gotContent = maskStoredCode("user-reset-password", parseJSON(t, `{"code":9999}`), "验证码9999")
	if gotParams.JSON() != `{"code":"******"}` || gotContent != "验证码******" {
		t.Errorf("got %s %q", gotParams.JSON(), gotContent)
	}
	for _, item := range []struct{ template, params string }{
		{"e2e-notice", `{"code":"123456"}`}, {"admin-sms-login", `{"name":"a"}`}, {"admin-sms-login", `null`},
	} {
		p := parseJSON(t, item.params)
		gotParams, gotContent = maskStoredCode(item.template, p, "正文123456")
		if gotParams.JSON() != p.JSON() || gotContent != "正文123456" {
			t.Errorf("%v: got %s %q", item, gotParams.JSON(), gotContent)
		}
	}
}

// 验证码范围：0 ≤ begin ≤ end ≤ 999999（code 列宽 6）。
func TestCodeConfigValidate(t *testing.T) {
	for _, item := range []struct {
		begin, end int
		ok         bool
	}{
		{100000, 999999, true}, {0, 0, true}, {9999, 9999, true}, {0, MaxEndCode, true},
		{5, 4, false}, {-1, 5, false}, {0, MaxEndCode + 1, false},
	} {
		cfg := DefaultCodeConfig()
		cfg.BeginCode, cfg.EndCode = item.begin, item.end
		if err := cfg.Validate(); (err == nil) != item.ok {
			t.Errorf("%d-%d: %v", item.begin, item.end, err)
		}
	}
}

// 回执字段的字符串化与输入同量级：超长指数的小数按 BigDecimal#toString 写科学计数法，不展开。
func TestReceiptFieldStringIsBounded(t *testing.T) {
	items, err := parseItemArray(`[{"err_code":1e999999,"err_msg":-1.5E-999999,"biz_id":{"a":[1,2]}}]`)
	if err != nil {
		t.Fatal(err)
	}
	for _, key := range []string{"err_code", "err_msg", "biz_id"} {
		if text := items[0].strOf(key); text == nil || len(*text) > 32 {
			t.Errorf("%s: %v", key, text)
		}
	}
}

// 后台发送 panic 时记录后结束，不拖垮进程；在途计数照常归零，之后的发送照常执行。
func TestRunBackgroundRecovers(t *testing.T) {
	s := &Service{}
	s.runBackground(1, func() { panic(errors.New("模拟渠道客户端故障")) })
	s.runBackground(2, func() { var m map[string]int; m["x"] = 1 })
	s.Wait(context.Background())
	done := false
	s.runBackground(3, func() { done = true })
	s.Wait(context.Background())
	if !done {
		t.Error("panic 之后的后台发送应照常执行")
	}
}

// TestWaitSettledAcrossGenerations 等待开始时的那一批在 ctx 结束后、锁内判断之前归零，且随即开始了新的一批（7e408d0
// 独立复现的交错，output/late-review-tests.RCVclZ/go-wait-generation.t83y2256）：这一次等待算已结束；新的一批在途时，
// 以它开始的等待仍为未结束，归零后为结束。
func TestWaitSettledAcrossGenerations(t *testing.T) {
	var f inflight
	f.add()
	f.mu.Lock()
	first := f.idle
	f.mu.Unlock()
	f.done()
	f.add()
	if !f.settled(first) {
		t.Fatal("等待的那一批已归零，之后开始的发送不应让它返回 false")
	}
	f.mu.Lock()
	second := f.idle
	f.mu.Unlock()
	if f.settled(second) {
		t.Fatal("新的一批仍在途")
	}
	f.done()
	if !f.settled(second) {
		t.Fatal("新的一批已归零")
	}
}

// TestWaitExpiredAcrossGenerations 经公开的 Wait 与真实的 runBackground 固定 9e9c27e 复核要求的交错（上一个用例只调
// settled，覆盖不到 wait 传给它的是哪一批）：期限在调用前已过、等待开始时那一批仍在途，select 只有 ctx 一路就绪；在
// ctx 分支与锁内判断之间（expired 钩子）按各例切换批次，不依赖调度时机。
func TestWaitExpiredAcrossGenerations(t *testing.T) {
	expired, cancel := context.WithCancel(context.Background())
	cancel()
	cases := []struct {
		name string
		// between 在两步之间执行：finishOld 让等待开始时就在途的那次发送结束（计数随之减一），start 再发起一次发送
		between func(finishOld, start func())
		want    bool
	}{
		{"那一批仍在途", func(_, _ func()) {}, false},
		{"那一批已归零", func(finishOld, _ func()) { finishOld() }, true},
		{"那一批归零后新的一批开始", func(finishOld, start func()) { finishOld(); start() }, true},
		{"新发送并入那一批后旧发送才结束", func(finishOld, start func()) { start(); finishOld() }, false},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			s := &Service{}
			releaseOld, releaseNew := make(chan struct{}), make(chan struct{})
			s.runBackground(1, func() { <-releaseOld })
			oldReleased := false
			finishOld := func() {
				oldReleased = true
				before := inflightCount(&s.sending)
				close(releaseOld)
				waitInflightCount(t, &s.sending, before-1)
			}
			start := func() { s.runBackground(2, func() { <-releaseNew }) }
			calls := 0
			s.sending.expired = func() {
				calls++
				c.between(finishOld, start)
			}
			if got := s.Wait(expired); got != c.want {
				t.Fatalf("Wait = %v，应为 %v", got, c.want)
			}
			if calls != 1 {
				t.Fatalf("应恰好经过一次 ctx 分支，实际 %d 次", calls)
			}
			s.sending.expired = nil
			if !oldReleased {
				close(releaseOld)
			}
			close(releaseNew)
			if !s.Wait(context.Background()) || inflightCount(&s.sending) != 0 {
				t.Fatal("全部发送结束后 Wait 应返回 true")
			}
		})
	}
}

func inflightCount(f *inflight) int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.count
}

// waitInflightCount 等在途数降到 n：发送协程在 send 返回之后才 done。10 秒内没到即失败（不无限等下去）。
func waitInflightCount(t *testing.T, f *inflight, n int) {
	t.Helper()
	deadline := time.Now().Add(10 * time.Second)
	for got := inflightCount(f); got != n; got = inflightCount(f) {
		if time.Now().After(deadline) {
			t.Fatalf("10 秒内在途数没有降到 %d，仍为 %d", n, got)
		}
		time.Sleep(time.Millisecond)
	}
}

// TestWaitWhileSending 停机时 HTTP 排空超时，仍在执行的请求在 Wait 期间与之后继续发起后台发送（生产的真实时序；测试也会
// 复用同一个 Service）：Wait 到截止仍有在途发送返回 false、不提前返回，没有在途时返回 true，不留下等待的协程，之后的
// 发送与 Wait 照常。-race 下运行（修订前过期的 Wait 留下 WaitGroup.Wait 协程，与之后从零开始的 Add 实报数据竞争）。
func TestWaitWhileSending(t *testing.T) {
	s := &Service{}
	release := make(chan struct{})
	s.runBackground(1, func() { <-release })
	deadline, cancel := context.WithTimeout(context.Background(), 50*time.Millisecond)
	defer cancel()
	started := time.Now()
	if s.Wait(deadline) {
		t.Fatal("截止时仍有在途发送，Wait 应返回 false")
	}
	if elapsed := time.Since(started); elapsed < 40*time.Millisecond {
		t.Fatalf("Wait 应等到截止，实际 %v", elapsed)
	}
	close(release)
	if !s.Wait(context.Background()) {
		t.Fatal("发送结束后 Wait 应返回 true")
	}

	expired, cancelExpired := context.WithCancel(context.Background())
	cancelExpired()
	var senders sync.WaitGroup
	var sent sync.Map
	for g := 0; g < 8; g++ {
		senders.Add(1)
		go func() {
			defer senders.Done()
			for i := 0; i < 200; i++ {
				key := g*1000 + i
				s.runBackground(int64(key), func() { sent.Store(key, true) })
				s.Wait(expired) // 截止已过：按此刻的在途数返回，不阻塞
			}
		}()
	}
	senders.Wait()
	if !s.Wait(context.Background()) {
		t.Fatal("全部发送结束后 Wait 应返回 true")
	}
	count := 0
	sent.Range(func(any, any) bool { count++; return true })
	if count != 8*200 {
		t.Fatalf("执行了 %d 次发送，应为 %d", count, 8*200)
	}
	s.sending.mu.Lock()
	defer s.sending.mu.Unlock()
	if s.sending.count != 0 {
		t.Fatalf("在途计数 %d", s.sending.count)
	}
}

// 启用的模板里有 params 畸形的行时，精简列表按系统异常（Java 实跑：output/opus56-go/bus-probe）。
func TestSmsTemplateListRejectsBadParams(t *testing.T) {
	for params, ok := range map[string]bool{`["a"]`: true, `[{}]`: false} {
		gdb := dbtest.WithIDs(t, 1)
		if err := gdb.Callback().Query().After("gorm:query").Register("params", func(tx *gorm.DB) {
			(*tx.Statement.Dest.(*[]model.SmsTemplate))[0].Params = &params
		}); err != nil {
			t.Fatal(err)
		}
		rows, err := (&Service{db: gdb}).GetSmsTemplateListByStatus(context.Background(), 0)
		if (err == nil) != ok || ok && len(rows) != 1 {
			t.Errorf("params=%s 得到 %d 行，%v", params, len(rows), err)
		}
	}
}
