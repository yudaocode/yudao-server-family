package db

import (
	"testing"
	"time"
)

// TestCleanCutoffMatchesJava 期望来自 output/family-six-system-infra.PUzvG2/go/r7/cutoff-probe/CutoffProbe.java
// 在 JDK 17.0.17 上的实跑：`LocalDateTime.now(Clock.fixed(时刻, 时区)).minusDays(天数)`。包括夏令时跳过与重复的
// 时刻（Europe/Berlin、America/New_York）、跨月与闰日，纳秒按微秒截去。
func TestCleanCutoffMatchesJava(t *testing.T) {
	cases := []struct {
		instant, zone string
		days          int
		java, want    string
	}{
		{"2026-03-30T00:30:00Z", "Europe/Berlin", 1, "2026-03-29T02:30", "2026-03-29 02:30:00"},
		{"2026-03-30T00:30:00.123456789Z", "Europe/Berlin", 1, "2026-03-29T02:30:00.123456789", "2026-03-29 02:30:00.123456"},
		{"2026-10-26T01:30:00Z", "Europe/Berlin", 1, "2026-10-25T02:30", "2026-10-25 02:30:00"},
		{"2026-10-25T00:30:00Z", "Europe/Berlin", 0, "2026-10-25T02:30", "2026-10-25 02:30:00"},
		{"2026-03-31T00:30:00Z", "Europe/Berlin", 30, "2026-03-01T02:30", "2026-03-01 02:30:00"},
		{"2024-03-01T04:00:00Z", "Asia/Shanghai", 1, "2024-02-29T12:00", "2024-02-29 12:00:00"},
		{"2026-01-01T00:00:00.000001Z", "Asia/Shanghai", 14, "2025-12-18T08:00:00.000001", "2025-12-18 08:00:00.000001"},
		{"2026-11-02T06:30:00Z", "America/New_York", 1, "2026-11-01T01:30", "2026-11-01 01:30:00"},
		{"2026-03-08T08:30:00Z", "America/New_York", 1, "2026-03-07T04:30", "2026-03-07 04:30:00"},
	}
	for _, c := range cases {
		now, err := time.Parse(time.RFC3339Nano, c.instant)
		if err != nil {
			t.Fatal(err)
		}
		loc, err := time.LoadLocation(c.zone)
		if err != nil {
			t.Fatal(err)
		}
		if got := CleanCutoff(now, loc, c.days); got != c.want {
			t.Errorf("%s %s -%d 天：Java %s，期望 %q，得到 %q", c.instant, c.zone, c.days, c.java, c.want, got)
		}
	}
}

// TestCleanCutoffKeepsSkippedWallClock 夏令时跳过的墙上时刻不按时区规则规范化：time.AddDate 会把柏林
// 2026-03-29 02:30 规范化为 03:30，多删一小时的行（复审的纯组件实证 go-job-clean-wall-clock.h255Qg）。
func TestCleanCutoffKeepsSkippedWallClock(t *testing.T) {
	berlin, err := time.LoadLocation("Europe/Berlin")
	if err != nil {
		t.Fatal(err)
	}
	now := time.Date(2026, 3, 30, 2, 30, 0, 0, berlin)
	if normalized := now.AddDate(0, 0, -1).Format(time.DateTime); normalized != "2026-03-29 03:30:00" {
		t.Fatalf("前提不成立：AddDate 得到 %s", normalized)
	}
	if got := CleanCutoff(now, berlin, 1); got != "2026-03-29 02:30:00" {
		t.Fatalf("得到 %q", got)
	}
}
