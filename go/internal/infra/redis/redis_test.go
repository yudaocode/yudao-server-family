package redis

import (
	"testing"

	"yudao-server-family/go/internal/framework/common/util/properties"
	"yudao-server-family/go/internal/framework/web"
)

func TestBuildCommandStats(t *testing.T) {
	stats, err := buildCommandStats([]properties.Entry{
		{Key: "cmdstat_client|setinfo", Value: "calls=2,usec=7,usec_per_call=3.50,rejected_calls=0,failed_calls=0"},
		// Redis 6 没有 rejected_calls：usec 之后仍有逗号
		{Key: "cmdstat_get", Value: "calls=+3,usec=-1,usec_per_call=0.00"},
		// 没有 cmdstat_ 前缀时 command 为空串；usec= 取第一次出现（usec_per_call= 不算）
		{Key: "other", Value: "usec_per_call=9,calls=1,usec=5,"},
	})
	if err != nil {
		t.Fatal(err)
	}
	want := []CommandStat{{"client|setinfo", 2, 7}, {"get", 3, -1}, {"", 1, 5}}
	if len(stats) != len(want) {
		t.Fatalf("%v", stats)
	}
	for i := range want {
		if stats[i] != want[i] {
			t.Errorf("第 %d 条：%v，应为 %v", i, stats[i], want[i])
		}
	}
	// 取不到（usec 之后没有逗号）、空串、非数字、溢出：NumberFormatException
	for _, value := range []string{"calls=1,usec=2", "calls=,usec=1,", "calls=1x,usec=1,", "calls=9223372036854775808,usec=1,", "usec=1,"} {
		if _, err := buildCommandStats([]properties.Entry{{Key: "cmdstat_x", Value: value}}); err == nil {
			t.Errorf("%q 应失败", value)
		}
	}
}

func TestPropertiesJSON(t *testing.T) {
	body, err := web.Marshal(RedisMonitorRespVO{
		Info:         orderedProperties{{Key: "b", Value: "中\"<"}, {Key: "a", Value: ""}},
		DBSize:       9007199254740993,
		CommandStats: []CommandStat{},
	})
	if err != nil {
		t.Fatal(err)
	}
	if got := string(body); got != `{"info":{"b":"中\"<","a":""},"dbSize":"9007199254740993","commandStats":[]}` {
		t.Errorf("%s", got)
	}
	if body, _ := web.Marshal(orderedProperties(nil)); string(body) != "{}" {
		t.Errorf("空 Properties：%s", body)
	}
}
