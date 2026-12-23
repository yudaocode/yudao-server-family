package captcha

import (
	"context"
	"fmt"
	"strings"
	"sync"
	"testing"
	"time"
)

// memoryStore 单元测试用的存储：Take 在一把锁内读删，模拟 Redis GETDEL 的原子性。
type memoryStore struct {
	mu   sync.Mutex
	data map[string]string
}

func newMemoryStore() *memoryStore { return &memoryStore{data: map[string]string{}} }

func (s *memoryStore) Set(_ context.Context, key, value string, _ time.Duration) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.data[key] = value
	return nil
}

func (s *memoryStore) Take(_ context.Context, key string) (string, bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	value, ok := s.data[key]
	delete(s.data, key)
	return value, ok, nil
}

func (s *memoryStore) Delete(_ context.Context, key string) (bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	_, ok := s.data[key]
	delete(s.data, key)
	return ok, nil
}

func (s *memoryStore) keysWithPrefix(prefix string) []string {
	s.mu.Lock()
	defer s.mu.Unlock()
	var keys []string
	for key := range s.data {
		if strings.HasPrefix(key, prefix) {
			keys = append(keys, key)
		}
	}
	return keys
}

const testToken = "0123456789abcdef0123456789abcdef"

func newTestEngine(t *testing.T, kind Type) (*Engine, *memoryStore) {
	t.Helper()
	store := newMemoryStore()
	engine, missing, err := NewEngine(kind, "芋道源码", store)
	if err != nil {
		t.Fatal(err)
	}
	if len(missing) > 0 {
		t.Fatalf("内置字体缺少水印字形 %q", string(missing))
	}
	return engine, store
}

func putBlock(store *memoryStore) string {
	key := generateKey()
	store.data[keyPrefix+testToken] = point{SecretKey: key, X: 230, Y: 5}.json()
	return key
}

func answer(t *testing.T, key, x, y string) *string {
	t.Helper()
	value, err := encrypt(fmt.Sprintf(`{"x":%s,"y":%s}`, x, y), key)
	if err != nil {
		t.Fatal(err)
	}
	return &value
}

func TestBlockPuzzleGenerateRangeAndAssets(t *testing.T) {
	engine, store := newTestEngine(t, BlockPuzzle)
	for i := 0; i < 10; i++ {
		generated, rep, err := engine.Get(context.Background())
		if err != nil || rep != nil {
			t.Fatalf("get: %v %v", rep, err)
		}
		stored := store.data[keyPrefix+generated.Token]
		p, ok := parsePoint(stored)
		if !ok || p.X < 200 || p.X > 262 || p.Y != 5 || p.SecretKey != generated.SecretKey {
			t.Fatalf("挑战坐标不正确: %s", stored)
		}
		if !isGeneratedToken(generated.Token) || generated.JigsawImageBase64 == nil || generated.OriginalImageBase64 == "" {
			t.Fatalf("生成结果不完整: %+v", generated)
		}
	}
	for _, image := range engine.images.originals {
		if image.Bounds().Dx() != 310 || image.Bounds().Dy() != 155 {
			t.Fatalf("底图尺寸应为 310×155")
		}
	}
	for _, image := range engine.images.blocks {
		if image.Bounds().Dx() != 47 || image.Bounds().Dy() != 155 {
			t.Fatalf("滑块模板尺寸应为 47×155")
		}
	}
	if waterMarkWidth("芋道源码", 12) != 53 {
		t.Fatalf("水印宽度计算与 AJ 不一致")
	}
}

func TestBlockPuzzleRejectsOverflowAndOutOfRange(t *testing.T) {
	engine, store := newTestEngine(t, BlockPuzzle)
	for _, c := range [][2]string{
		{"-2147483648", "5"}, {"2147483878", "5"}, {"1e300", "5"}, {"-1e300", "5"},
		{"230", "-2147483648"}, {"311", "5"}, {"230", "156"}, {"NaN", "5"}, {"224", "5"}, {"236", "5"}, {"230", "4"}, {"230", "6"},
	} {
		key := putBlock(store)
		rep, err := engine.Check(context.Background(), testToken, answer(t, key, c[0], c[1]))
		if err != nil || rep == nil || rep.Code != "6111" {
			t.Errorf("%v: rep=%v err=%v", c, rep, err)
		}
		if len(store.data) != 0 {
			t.Fatalf("失败后挑战也应被消费")
		}
	}
}

func TestBlockPuzzleToleranceBoundary(t *testing.T) {
	engine, store := newTestEngine(t, BlockPuzzle)
	for _, x := range []string{"225", "235", "235.9"} {
		key := putBlock(store)
		if rep, err := engine.Check(context.Background(), testToken, answer(t, key, x, "5.9")); rep != nil || err != nil {
			t.Errorf("横向相差 5 应通过 %s: %v %v", x, rep, err)
		}
	}
}

func TestBlockPuzzlePassesOnceAndTicketIsSingleUse(t *testing.T) {
	engine, store := newTestEngine(t, BlockPuzzle)
	key := putBlock(store)
	pointJSON := answer(t, key, "234.9", "5")
	if rep, err := engine.Check(context.Background(), testToken, pointJSON); rep != nil || err != nil {
		t.Fatalf("应通过: %v %v", rep, err)
	}
	if rep, _ := engine.Check(context.Background(), testToken, pointJSON); rep == nil || rep.Code != "6110" {
		t.Fatalf("同一挑战第二次校验应失效: %v", rep)
	}
	ticket, _ := encrypt(testToken+`---{"x":234.9,"y":5}`, key)
	if _, passed, _ := engine.Verification(context.Background(), ticket); !passed {
		t.Fatalf("二级票据应通过一次")
	}
	if message, passed, _ := engine.Verification(context.Background(), ticket); passed || message != CaptchaInvalid {
		t.Fatalf("二级票据只能用一次: %s", message)
	}
	if message, passed, _ := engine.Verification(context.Background(), "  "); passed || message != CaptchaInvalid {
		t.Fatalf("空白票据按查不到处理: %s", message)
	}
	if message, passed, _ := engine.Verification(context.Background(), ""); passed || message != "captchaVerification不能为空" {
		t.Fatalf("空票据: %s", message)
	}
}

func TestConcurrentChecksIssueOneTicket(t *testing.T) {
	engine, store := newTestEngine(t, BlockPuzzle)
	key := putBlock(store)
	var wg sync.WaitGroup
	var mu sync.Mutex
	passed := 0
	// 所有答案都在容差内，拿到挑战的那个请求必然通过
	var answers []*string
	for x := 226; x <= 234; x++ {
		answers = append(answers, answer(t, key, fmt.Sprint(x), "5"))
	}
	for _, pointJSON := range answers {
		wg.Add(1)
		go func(pointJSON *string) {
			defer wg.Done()
			rep, err := engine.Check(context.Background(), testToken, pointJSON)
			if err == nil && rep == nil {
				mu.Lock()
				passed++
				mu.Unlock()
			}
		}(pointJSON)
	}
	wg.Wait()
	if passed != 1 || len(store.keysWithPrefix(secondKeyPrefix)) != 1 {
		t.Fatalf("并发校验应只通过一次，实际 %d 次，票据 %d 张", passed, len(store.keysWithPrefix(secondKeyPrefix)))
	}
}

func TestCheckTokenCannotReachSecondLevelKeys(t *testing.T) {
	engine, store := newTestEngine(t, BlockPuzzle)
	ticketKey := secondKeyPrefix + "abc"
	store.data[ticketKey] = testToken
	x := "x"
	for _, token := range []string{"second-abc", "", "null", "0123456789ABCDEF0123456789ABCDEF", "../x"} {
		if rep, err := engine.Check(context.Background(), token, &x); err != nil || rep == nil || rep.Code != "6110" {
			t.Errorf("token %q: %v %v", token, rep, err)
		}
	}
	if _, ok := store.data[ticketKey]; !ok {
		t.Fatalf("二级票据不应被一级校验消费")
	}
}

func TestClickWordPoints(t *testing.T) {
	engine, store := newTestEngine(t, ClickWord)
	key := generateKey()
	var points []string
	for _, p := range [][2]int32{{20, 30}, {80, 40}, {150, 60}} {
		points = append(points, point{SecretKey: key, X: p[0], Y: p[1]}.json())
	}
	stored := "[" + strings.Join(points, ",") + "]"
	for _, answerPoints := range []string{
		`[{"x":20,"y":30},{"x":80,"y":40},{"x":150,"y":86}]`,
		`[{"x":46,"y":30},{"x":80,"y":40},{"x":150,"y":60}]`,
		`[{"x":120,"y":30},{"x":80,"y":40}]`,                               // 少点，但先遇到不对的点
		`[{"x":1,"y":1},{"x":20,"y":30},{"x":80,"y":40},{"x":150,"y":60}]`, // 多出的点在前面
	} {
		store.data[keyPrefix+testToken] = stored
		encrypted, _ := encrypt(answerPoints, key)
		if rep, err := engine.Check(context.Background(), testToken, &encrypted); err != nil || rep == nil || rep.Code != "6111" {
			t.Errorf("%s: %v %v", answerPoints, rep, err)
		}
	}
	// 少点而前面的点都对：AJ 数组越界，按系统异常返回，挑战已消费，不签发票据
	for _, answerPoints := range []string{`[{"x":20,"y":30},{"x":80,"y":40}]`, `[]`} {
		store.data[keyPrefix+testToken] = stored
		encrypted, _ := encrypt(answerPoints, key)
		if rep, err := engine.Check(context.Background(), testToken, &encrypted); rep != nil || err == nil {
			t.Errorf("少点应按系统异常返回 %s: %v %v", answerPoints, rep, err)
		}
	}
	if len(store.data) != 0 {
		t.Fatalf("失败后不应留下挑战或票据: %v", store.data)
	}
	for _, answerPoints := range []string{
		`[{"x":20,"y":30},{"x":80,"y":40},{"x":150,"y":60},{"x":1,"y":1}]`, // 多出的点忽略
		`[{"x":45,"y":5},{"x":55,"y":65},{"x":150,"y":60}]`,
		`[{"x":22,"y":31},{"x":79,"y":45},{"x":150,"y":60}]`,
		`[{"x":-5,"y":31},{"x":79,"y":45},{"x":150,"y":60}]`, // 图片外但在容差内，AJ 只比较差值
	} {
		store.data[keyPrefix+testToken] = stored
		encrypted, _ := encrypt(answerPoints, key)
		if rep, err := engine.Check(context.Background(), testToken, &encrypted); rep != nil || err != nil {
			t.Errorf("容差内应通过 %s: %v %v", answerPoints, rep, err)
		}
	}
}

func TestClickWordGenerate(t *testing.T) {
	engine, store := newTestEngine(t, ClickWord)
	generated, rep, err := engine.Get(context.Background())
	if err != nil || rep != nil {
		t.Fatalf("get: %v %v", rep, err)
	}
	if len(generated.WordList) != 3 || generated.JigsawImageBase64 != nil {
		t.Fatalf("文字点选应返回 3 个字: %+v", generated.WordList)
	}
	points := parsePoints(store.data[keyPrefix+generated.Token])
	if len(points) != 3 {
		t.Fatalf("挑战应有 3 个点")
	}
	for i := 1; i < len(points); i++ {
		if points[i].point.X <= points[i-1].point.X {
			t.Fatalf("答案应从左到右排列: %+v", points)
		}
	}
}

func TestPictureWordCaseInsensitiveAndSingleUse(t *testing.T) {
	engine, store := newTestEngine(t, PictureWord)
	generated, rep, err := engine.Get(context.Background())
	if err != nil || rep != nil {
		t.Fatalf("get: %v %v", rep, err)
	}
	code, key, _ := strings.Cut(store.data[keyPrefix+generated.Token], ",")
	if len(code) != 4 || key != generated.SecretKey {
		t.Fatalf("挑战格式不正确: %s", store.data[keyPrefix+generated.Token])
	}
	wrong := "0000"
	if rep, _ := engine.Check(context.Background(), generated.Token, &wrong); rep == nil || rep.Code != "6111" {
		t.Fatalf("错码应失败: %v", rep)
	}
	if rep, _ := engine.Check(context.Background(), generated.Token, &code); rep == nil || rep.Code != "6110" {
		t.Fatalf("失败后挑战已消费: %v", rep)
	}
	store.data[keyPrefix+testToken] = "AB2C," + key
	lower := "ab2c"
	if rep, err := engine.Check(context.Background(), testToken, &lower); rep != nil || err != nil {
		t.Fatalf("不区分大小写应通过: %v %v", rep, err)
	}
	ticket, _ := encrypt(testToken+"---ab2c", key)
	if _, passed, _ := engine.Verification(context.Background(), ticket); !passed {
		t.Fatalf("票据应按用户输入原样加密")
	}
	store.data[keyPrefix+testToken] = "AB2C," + key
	if rep, _ := engine.Check(context.Background(), testToken, nil); rep == nil || rep.Code != "6111" {
		t.Fatalf("pointJson 为 null 应失败: %v", rep)
	}
	store.data[keyPrefix+testToken] = "AB2C," + key
	if rep, _ := engine.Check(context.Background(), testToken, new(" ab2c ")); rep == nil || rep.Code != "6111" {
		t.Fatalf("首尾空白不去掉: %v", rep)
	}
}

func TestEmbeddedFontsCoverCaptchaCharacters(t *testing.T) {
	engine, _ := newTestEngine(t, ClickWord)
	if missing := missingGlyphs(engine.cjk, hanZi); len(missing) > 0 {
		t.Fatalf("中文字体缺字: %q", string(missing))
	}
	if missing := missingGlyphs(engine.latin, pictureChars); len(missing) > 0 {
		t.Fatalf("拉丁字体缺字: %q", string(missing))
	}
}
