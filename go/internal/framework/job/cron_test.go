package job

import (
	"bufio"
	"compress/gzip"
	"encoding/hex"
	"fmt"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"
)

// TestCronMatchesQuartz 逐条对照 Quartz 2.5.2 实跑的结果（JDK 17.0.17，类加载在 2026 年，MAX_YEAR 为 2126）：
// 是否有效，以及从起点起连续 5 次触发。样本含 output/go/quartz-fuzz 的 4000 条，加上夏令时、字符级随机
// （空白、控制字符、非 ASCII 的大写与数字、溢出）与带毫秒的起点，生成与探针在
// output/family-six-system-infra.PUzvG2/go/cron-probe。
func TestCronMatchesQuartz(t *testing.T) {
	restore := maxYear
	maxYear = 2126
	defer func() { maxYear = restore }()

	file, err := os.Open("testdata/quartz_probe.tsv.gz")
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	reader, err := gzip.NewReader(file)
	if err != nil {
		t.Fatal(err)
	}
	scanner := bufio.NewScanner(reader)
	zones := map[string]*time.Location{}
	total, valid, failed, skipped := 0, 0, 0, 0
	// 样本分组（编号首字母）：f 为 go-quartz 对照的原 4000 条，d 夏令时、r 字符级随机、m 毫秒起点为扩展集
	groupTotal, groupRun := map[byte]int{}, map[byte]int{}
	for scanner.Scan() {
		fields := strings.Split(scanner.Text(), "\t")
		id, zone, startText, exprHex, want := fields[0], fields[1], fields[2], fields[3], strings.Join(fields[4:], "\t")
		total++
		groupTotal[id[0]]++
		loc := zones[zone]
		if loc == nil {
			if loc, err = time.LoadLocation(zone); err != nil {
				t.Fatal(err)
			}
			zones[zone] = loc
		}
		if !tzdataMatchesJDK(zone, loc) {
			skipped++
			continue
		}
		groupRun[id[0]]++
		raw, err := hex.DecodeString(exprHex)
		if err != nil {
			t.Fatal(err)
		}
		start, err := strconv.ParseInt(startText, 10, 64)
		if err != nil {
			t.Fatal(err)
		}
		got := probe(string(raw), time.UnixMilli(start), loc)
		if want != "INVALID" {
			valid++
		}
		if got != want {
			failed++
			if failed <= 20 {
				t.Errorf("%s %s %q 起点 %s：期望 %s，实际 %s", id, zone, raw, time.UnixMilli(start).UTC(), want, got)
			}
		}
	}
	if err := scanner.Err(); err != nil {
		t.Fatal(err)
	}
	if total != 9740 {
		t.Fatalf("样本数 %d，期望 9740", total)
	}
	if failed > 0 {
		t.Fatalf("%d/%d 条与 Quartz 不一致", failed, total-skipped)
	}
	if skipped > 200 {
		t.Fatalf("跳过 %d 条，超出预期（只有 Africa/Casablanca 可能因时区库版本跳过）", skipped)
	}
	// 原 4000 条必须全部执行；跳过只允许出现在扩展集的夏令时组
	if groupTotal['f'] != 4000 || groupRun['f'] != 4000 {
		t.Fatalf("原 4000 条样本只执行了 %d/%d 条", groupRun['f'], groupTotal['f'])
	}
	for _, g := range []byte{'r', 'm'} {
		if groupRun[g] != groupTotal[g] {
			t.Fatalf("扩展组 %c 跳过了 %d 条", g, groupTotal[g]-groupRun[g])
		}
	}
	t.Logf("%d 条一致（有效 %d 条）：原 4000 条全部执行；扩展集 %d 条中夏令时组因本机时区库与 JDK 的 Africa/Casablanca 不同跳过 %d 条",
		total-skipped, valid, total-groupTotal['f'], skipped)
}

// TestCronYearBoundMatchesQuartz Java oracle 部分：年份与日历边界的 210 条（35 个表达式 × 3 个起点 × 2 个时区），
// 每条由 Quartz 2.5.2 在独立 JVM 实跑（output/family-six-system-infra.PUzvG2/go/year-bound），逐条一致。
// 每条限 2 秒、整组限 20 秒，超时立即失败，不会拖住整个 go test。
func TestCronYearBoundMatchesQuartz(t *testing.T) {
	restore := maxYear
	maxYear = 2126
	defer func() { maxYear = restore }()

	data, err := os.ReadFile("testdata/year_bound_probe.tsv")
	if err != nil {
		t.Fatal(err)
	}
	lines := strings.Split(strings.TrimSpace(string(data)), "\n")
	if len(lines) != 210 {
		t.Fatalf("样本数 %d，期望 210", len(lines))
	}
	deadline := time.Now().Add(20 * time.Second)
	invalid := 0
	for _, line := range lines {
		fields := strings.Split(line, "\t")
		raw, err := hex.DecodeString(fields[3])
		if err != nil {
			t.Fatal(err)
		}
		loc, err := time.LoadLocation(fields[1])
		if err != nil {
			t.Fatal(err)
		}
		start, err := strconv.ParseInt(fields[2], 10, 64)
		if err != nil {
			t.Fatal(err)
		}
		label := fmt.Sprintf("%s %s %q 起点 %s", fields[0], fields[1], raw, time.UnixMilli(start).UTC())
		got := within(t, label, 2*time.Second, deadline, func() string { return probe(string(raw), time.UnixMilli(start), loc) })
		want := strings.Join(fields[4:], "\t")
		if want == "INVALID" {
			invalid++
		}
		if got != want {
			t.Errorf("%s：期望 %s，实际 %s", label, want, got)
		}
	}
	t.Logf("Java oracle：%d 条逐条一致（Java 判为不正确 %d 条）", len(lines), invalid)
}

// TestCronYearExpansionIsBounded Go 纯逻辑部分，没有 Java oracle：下面 6 个表达式 Java 展开年份时耗尽 256 MB 堆
// （year-bound/java_failed.tsv 的 5 个）或数值回绕不终止，Go 按迭代次数上限报表达式不正确；超过 2999 的单个年份
// 与范围记为哨兵，不进入日历换算（修复前 `2147483646` 在 timeAfter 的日历换算里死循环）。每项限 1 秒。
func TestCronYearExpansionIsBounded(t *testing.T) {
	restore := maxYear
	maxYear = 2126
	defer func() { maxYear = restore }()

	deadline := time.Now().Add(10 * time.Second)
	for _, expression := range []string{
		"0 0 0 1 1 ? 1970-2147483647", "0 0 0 1 1 ? 2147483640-2147483647", "0 0 0 1 1 ? 3001-2147483646",
		"0 0 0 1 1 ? 0-2147483647/2", "0 0 0 1 1 ? 1970-2147483646/7", "0 0 0 1 1 ? 2147483000-2147483647/1000",
	} {
		err := within(t, expression, time.Second, deadline, func() error { _, err := ParseCron(expression); return err })
		if err == nil {
			t.Errorf("%q：期望表达式不正确", expression)
		}
	}
	// 预算按整个表达式累计：每段都远在上限内，合计超过 2^20 次同样拒绝（Java 照常逐个插入，耗时随长度增长）；
	// 合计不超过时照常解析。每项都要走满约 2^20 次，-race 与高负载下慢数倍：每项限 10 秒、这组合计 60 秒
	aggregate := time.Now().Add(60 * time.Second)
	years := func(n int) string { return strings.TrimSuffix(strings.Repeat("1970-2999,", n), ",") } // 每段 1030 次
	repeat := func(token string, n int) string { return strings.TrimSuffix(strings.Repeat(token+",", n), ",") }
	for label, expression := range map[string]string{
		"年份 1100 段（1,133,000 次）":         "0 0 0 1 1 ? " + years(1100),
		"秒 310 段加年份 1000 段（1,048,605 次）": repeat("0-59", 310) + " 0 0 1 1 ? " + years(1000),
		// 「LW」不经 addToSet，同样计入：其它字段 1,048,556 次，加 21 个超过 2^20
		"LW 21 个加年份 1018 段": "0 0 0 " + repeat("LW", 21) + " * ? " + years(1018),
	} {
		err := within(t, label, 10*time.Second, aggregate, func() error { _, err := ParseCron(expression); return err })
		if err == nil {
			t.Errorf("%s：期望表达式不正确", label)
		}
	}
	under := "0 0 0 1 1 ? " + years(1000) // 1,030,000 次加其它字段
	cron := within(t, "年份 1000 段", 10*time.Second, aggregate, func() *Cron { c, _ := ParseCron(under); return c })
	deadline = time.Now().Add(10 * time.Second)
	if cron == nil || len(cron.years.values) != 1030 || cron.expandSteps > maxExpandSteps {
		t.Fatalf("合计不超过预算时应照常解析：%v", cron != nil)
	}
	exact := "0 0 0 " + repeat("LW", 20) + " * ? " + years(1018)
	cron = within(t, "LW 20 个加年份 1018 段", 10*time.Second, aggregate, func() *Cron { c, _ := ParseCron(exact); return c })
	if cron == nil || cron.expandSteps != maxExpandSteps {
		steps := int64(-1)
		if cron != nil {
			steps = cron.expandSteps
		}
		t.Fatalf("恰好 2^20 次应照常解析：展开 %d 次", steps)
	}
	start := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
	// 2999 也大于 MAX_YEAR（2126），getTimeAfter 到那一年即返回 null：只有 2100 触发一次
	once2100 := strconv.FormatInt(time.Date(2100, 1, 1, 0, 0, 0, 0, time.UTC).UnixMilli(), 10) + "\tEND"
	for expression, want := range map[string]string{
		"0 0 0 1 1 ? 2147483646":           "END",
		"0 0 0 1 1 ? 3000-3005,2147483000": "END",
		"0 0 0 1 1 ? 2100,2999-3001":       once2100,
	} {
		cron, err := ParseCron(expression)
		if err != nil {
			t.Fatalf("%q：%v", expression, err)
		}
		if last := cron.years.last(); last != yearBeyond {
			t.Errorf("%q：年份集合的最大值 %d，期望哨兵 %d", expression, last, yearBeyond)
		}
		for _, v := range cron.years.values {
			if v > yearBeyond {
				t.Errorf("%q：年份集合保留了原值 %d", expression, v)
			}
		}
		got := within(t, expression, time.Second, deadline, func() string { return probe(expression, start, time.UTC) })
		if got != want {
			t.Errorf("%q：期望 %s，实际 %s", expression, want, got)
		}
	}
}

// TestCronBudgetCoversCalendarBranches 「L」「W」「#」等日历取值不经 addToSet，同样每个计入展开预算，
// 与普通的单个取值相同（各取值的解析结果另由 Quartz 样本覆盖）。
func TestCronBudgetCoversCalendarBranches(t *testing.T) {
	steps := func(expression string) int64 {
		cron, err := ParseCron(expression)
		if err != nil {
			t.Fatalf("%q：%v", expression, err)
		}
		return cron.expandSteps
	}
	for _, token := range []string{"L", "L-3", "LW", "L-3W", "15W"} {
		if got, want := steps("0 0 0 "+token+" * ?"), steps("0 0 0 1 * ?"); got != want {
			t.Errorf("日 %q：展开 %d 次，期望与单个日期相同的 %d 次", token, got, want)
		}
		if got, want := steps("0 0 0 "+token+","+token+" * ?"), steps("0 0 0 1,1 * ?"); got != want {
			t.Errorf("日 %q 两个：展开 %d 次，期望 %d 次", token, got, want)
		}
	}
	for _, token := range []string{"5L", "5#2", "L", "FRIL", "MON#2"} {
		if got, want := steps("0 0 0 ? * "+token), steps("0 0 0 ? * 5"); got != want {
			t.Errorf("星期 %q：展开 %d 次，期望与单个星期相同的 %d 次", token, got, want)
		}
	}
}

// TestCronLengthIsBounded 超过 maxExpressionLength 字节的表达式不分词、按不正确拒绝；恰好等于上限的照常解析。
func TestCronLengthIsBounded(t *testing.T) {
	base := "0 0 0 * * ?"
	padded := base + strings.Repeat(" ", maxExpressionLength-len(base))
	if !ValidCron(padded) {
		t.Fatalf("长度 %d 应照常解析", len(padded))
	}
	if ValidCron(padded + " ") {
		t.Fatalf("长度 %d 超过上限，应按不正确拒绝", len(padded)+1)
	}
}

// within 在 limit 与整组的 deadline 内取 fn 的结果，超时立即让用例失败。
func within[T any](t *testing.T, label string, limit time.Duration, deadline time.Time, fn func() T) T {
	t.Helper()
	if rest := time.Until(deadline); rest < limit {
		limit = rest
	}
	result := make(chan T, 1)
	go func() { result <- fn() }()
	select {
	case v := <-result:
		return v
	case <-time.After(limit):
		t.Fatalf("%s：%s 内没有结束", label, limit)
		panic("unreachable")
	}
}

// tzdataMatchesJDK 本机时区库与 JDK 17.0.17 的 tzdata 是否一致。只检查 Africa/Casablanca：JDK 在 2026-11 为 +01，
// 本机 macOS 的 zoneinfo 与 Go 1.27.4 自带的 zoneinfo.zip 实测为 +00（时区库的差异，与 Cron 计算无关），
// 这类机器上跳过该时区的样本。
func tzdataMatchesJDK(zone string, loc *time.Location) bool {
	if zone != "Africa/Casablanca" {
		return true
	}
	_, offset := time.UnixMilli(1793487659000).In(loc).Zone()
	return offset == 3600
}

func probe(expression string, start time.Time, loc *time.Location) string {
	cron, err := ParseCron(expression)
	if err != nil {
		return "INVALID"
	}
	var parts []string
	at := start
	for range 5 {
		next, ok, err := cron.NextAfter(at, loc)
		if err != nil {
			return strings.Join(append(parts, "EXC"), "\t")
		}
		if !ok {
			parts = append(parts, "END")
			break
		}
		parts = append(parts, strconv.FormatInt(next.UnixMilli(), 10))
		at = next
	}
	return strings.Join(parts, "\t")
}

func TestCronQuirks(t *testing.T) {
	shanghai, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Fatal(err)
	}
	start := time.Date(2026, 12, 6, 10, 0, 0, 0, shanghai)
	cases := []struct {
		expression string
		valid      bool
		first      string // 第一次触发（上海时间），空串表示不检查
	}{
		{"0 0 12 * * ?", true, "2026-12-06 12:00:00"},
		{"0 0 12 * * ? *", true, "2026-12-06 12:00:00"},
		{"0 99 * * * ?", true, "2026-12-06 10:01:00"}, // 99 被当作「*」
		{"0 0 0 ? * MON#3", true, "2026-12-21 00:00:00"},
		{"0 0 0 ? * MONFOO", true, "2026-12-07 00:00:00"}, // 名称之后多余的字符被忽略
		{"0 0 0 ? * mon", true, "2026-12-07 00:00:00"},
		{"0 0 0 ? * ſun", true, "2026-12-13 00:00:00"}, // Java toUpperCase：ſ 为 S
		{"0 0 0 1 1 ? 2025", true, ""},
		{"0 0 0 ? ? ?", false, ""},
		{"0 0 0 * * *", false, ""},
		{"0 0 0 * *", false, ""},
		{"0 0 0 L-31 * ?", false, ""},
		{"0 0 0 ? * MON#6", false, ""},
		{"0 0 0 ? * 1#３", true, "2026-12-20 00:00:00"}, // Integer#parseInt 接受全角数字
		{"", false, ""},
	}
	for _, tc := range cases {
		cron, err := ParseCron(tc.expression)
		if (err == nil) != tc.valid {
			t.Errorf("%q 有效性：期望 %v，实际 %v", tc.expression, tc.valid, err == nil)
			continue
		}
		if !tc.valid || tc.first == "" {
			continue
		}
		next, ok, err := cron.NextAfter(start, shanghai)
		if err != nil || !ok {
			t.Errorf("%q 没有下一次触发：%v", tc.expression, err)
			continue
		}
		if got := next.In(shanghai).Format(time.DateTime); got != tc.first {
			t.Errorf("%q 第一次触发：期望 %s，实际 %s", tc.expression, tc.first, got)
		}
	}
	// 「2025」年已过：有效但没有下一次触发（Quartz 调度时报「will never fire」）
	cron, _ := ParseCron("0 0 0 1 1 ? 2025")
	if _, ok, err := cron.NextAfter(start, shanghai); ok || err != nil {
		t.Errorf("过去的年份应没有下一次触发：ok=%v err=%v", ok, err)
	}
	// 秒字段只有逗号：解析通过（StringTokenizer 跳过空串），计算时取空集合的 first() 抛异常
	cron, err = ParseCron(", 0 0 ? * *")
	if err != nil {
		t.Fatalf("只有逗号的字段应解析通过：%v", err)
	}
	if _, _, err := cron.NextAfter(start, shanghai); err == nil {
		t.Error("取值集合为空时应返回错误")
	}
}

func TestNextTimes(t *testing.T) {
	cron, err := ParseCron("0/10 * * * * ?")
	if err != nil {
		t.Fatal(err)
	}
	start := time.Date(2026, 12, 6, 10, 0, 3, 500_000_000, time.UTC)
	times, err := cron.NextTimes(start, 3, time.UTC)
	if err != nil || len(times) != 3 {
		t.Fatalf("NextTimes: %v %v", times, err)
	}
	for i, want := range []int{10, 20, 30} {
		if times[i].Second() != want || times[i].Nanosecond() != 0 {
			t.Errorf("第 %d 次：%v", i+1, times[i])
		}
	}
	cron, _ = ParseCron("0 0 0 1 1 ? 2027")
	times, err = cron.NextTimes(start, 5, time.UTC)
	if err != nil || len(times) != 1 {
		t.Fatalf("只有一次触发：%v %v", times, err)
	}
}
