package file

import (
	"bufio"
	"encoding/json"
	"os"
	"strings"
	"testing"
)

// TestConfigNumberToStringMatchesJava 文件配置里字符串字段收到 JSON 数字：期望来自 output/go/config-number-probe 在
// JDK 17.0.17、hutool 5.8.48、Jackson 2.21.4 上的实跑（Jackson 读成 Map 再写回，hutool JSONUtil.toBean 读成配置类）。
func TestConfigNumberToStringMatchesJava(t *testing.T) {
	file, err := os.Open("testdata/config_number_probe.tsv")
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	scanner := bufio.NewScanner(file)
	cases := 0
	for scanner.Scan() {
		input, want, ok := strings.Cut(scanner.Text(), "\t")
		if !ok {
			t.Fatalf("行格式不对: %q", scanner.Text())
		}
		got, err := convertString(json.Number(input))
		if err != nil || got != want {
			t.Errorf("convertString(%s) = %v %v，Java %s", input, got, err, want)
		}
		cases++
	}
	if err := scanner.Err(); err != nil {
		t.Fatal(err)
	}
	if cases != 39 {
		t.Fatalf("用例 %d 条，应为 39 条", cases)
	}
}
