package ip

import (
	"bufio"
	"encoding/hex"
	"os"
	"strconv"
	"strings"
	"testing"
)

func readTSV(t *testing.T, path string) [][]string {
	t.Helper()
	file, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	var rows [][]string
	scanner := bufio.NewScanner(file)
	for scanner.Scan() {
		rows = append(rows, strings.Split(scanner.Text(), "\t"))
	}
	if err := scanner.Err(); err != nil {
		t.Fatal(err)
	}
	return rows
}

// javaKind 把错误归到 Java 抛出的异常类型：checkIP 的段数与取值上限是 Exception，其余是 NumberFormatException。
func javaKind(err error) string {
	message := err.Error()
	if strings.HasPrefix(message, "invalid ip address") || strings.HasPrefix(message, "ip part") {
		return "Exception"
	}
	return "NumberFormatException"
}

// TestMatchesJava testdata/java.tsv 是 Java 9be291b8 的 IPUtils#getAreaId（ip2region 2.7.0、JDK 17.0.17）对
// testdata/cases.tsv 的 196 条输入（十六进制 UTF-8）的实跑结果。
func TestMatchesJava(t *testing.T) {
	cases, expected := readTSV(t, "testdata/cases.tsv"), readTSV(t, "testdata/java.tsv")
	if len(cases) != 196 || len(expected) != len(cases) {
		t.Fatalf("用例数 %d、期望数 %d", len(cases), len(expected))
	}
	for i, row := range cases {
		want := expected[i]
		if want[0] != row[0] {
			t.Fatalf("第 %d 行编号不一致：%s / %s", i, row[0], want[0])
		}
		input, err := hex.DecodeString(row[1])
		if err != nil {
			t.Fatal(err)
		}
		id, err := GetAreaID(string(input))
		var got string
		if err != nil {
			got = "ERR\t" + javaKind(err)
		} else {
			got = "OK\t" + strconv.Itoa(int(id))
		}
		if got != want[1]+"\t"+want[2] {
			t.Errorf("%s %q：得到 %s，Java %s\t%s", row[0], input, got, want[1], want[2])
		}
	}
}

// TestJavaDigits 十进制数字表与 JDK 17.0.17 枚举的 Character#digit(c, 10) >= 0 的 BMP 字符一致。
func TestJavaDigits(t *testing.T) {
	rows := readTSV(t, "testdata/digits-jdk17.txt")
	var zeros []rune
	for _, row := range rows {
		if strings.HasPrefix(row[0], "count=") {
			if row[0] != "count=370" {
				t.Fatalf("意外的计数行 %s", row[0])
			}
			continue
		}
		value, err := strconv.ParseInt(strings.TrimPrefix(row[0], "0x"), 16, 32)
		if err != nil {
			t.Fatal(err)
		}
		zeros = append(zeros, rune(value))
	}
	if len(zeros) != len(javaDigitZeros) {
		t.Fatalf("段数 %d，期望 %d", len(javaDigitZeros), len(zeros))
	}
	for i, zero := range zeros {
		if javaDigitZeros[i] != zero {
			t.Errorf("第 %d 段：%#04x，期望 %#04x", i, javaDigitZeros[i], zero)
		}
	}
	count := 0
	for r := rune(0); r <= 0xFFFF; r++ {
		if _, ok := javaDigit(r); ok {
			count++
		}
	}
	if count != 370 {
		t.Errorf("数字个数 %d，期望 370", count)
	}
}

// TestParseJavaInt Integer#parseInt(s) 的符号、溢出与非 ASCII 数字（结果经 JDK 17.0.17 jshell 核对）。
func TestParseJavaInt(t *testing.T) {
	ok := map[string]int32{
		"0": 0, "-0": 0, "+7": 7, "007": 7, "2147483647": 2147483647, "-2147483648": -2147483648,
		"٣": 3, "１２": 12, "+０": 0, "00000000000000000002147483647": 2147483647,
	}
	for text, want := range ok {
		if got, parsed := parseJavaInt(text); !parsed || got != want {
			t.Errorf("parseJavaInt(%q) = %d, %v，期望 %d", text, got, parsed, want)
		}
	}
	for _, text := range []string{"", "+", "-", "2147483648", "-2147483649", "1 ", " 1", "1.0", "++1", "+-1", "𝟏", "\xff", "99999999999"} {
		if got, parsed := parseJavaInt(text); parsed {
			t.Errorf("parseJavaInt(%q) = %d，期望失败", text, got)
		}
	}
}

func TestAreas(t *testing.T) {
	if got := len(loadAreas()); got != 4047 { // area.csv 4046 行加「全球」
		t.Fatalf("地区数 %d", got)
	}
	china := GetArea(IDChina)
	if china == nil || china.Name != "中国" || china.Parent.ID != IDGlobal || len(china.Children) != 34 {
		t.Fatalf("中国：%+v", china)
	}
	if first := china.Children[0]; first.ID != 110000 || first.Name != "北京市" || first.Type != 2 {
		t.Errorf("中国的第一个子节点：%+v", first)
	}
	if GetArea(999999) != nil {
		t.Error("不存在的地区应为 nil")
	}
	cases := map[int32]string{
		310106: "上海市 上海市 静安区", 110101: "北京市 北京市 东城区", 110000: "北京市", 166: "美国",
		IDChina: "中国", IDGlobal: "全球",
	}
	for id, want := range cases {
		if got, ok := Format(id); !ok || got != want {
			t.Errorf("Format(%d) = %q, %v，期望 %q", id, got, ok, want)
		}
	}
	if _, ok := Format(999999); ok {
		t.Error("不存在的地区 Format 应失败")
	}
}
