package file

import (
	"bufio"
	"encoding/json"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"yudao-server-family/go/internal/framework/web"
)

// javaProbeCases testdata/java_probe.jsonl 的行数：读取中断或文件被截短时测试失败，而不是少比对几条。
const javaProbeCases = 452

// TestJavaProbe 期望来自 output/go/file-probe/FileProbe.java 在 JDK 17.0.17、hutool 5.8.48（基线版本；最初用 5.8.47 生成，
// 5.8.48 复跑逐字节相同）、Spring 6.2.19、Jackson 2.21.4 上的实跑（testdata/java_probe.jsonl，每行 [kind, input, Java 结果]），被测逻辑逐字取自 yudao 9be291b8。
func TestJavaProbe(t *testing.T) {
	file, err := os.Open(filepath.Join("testdata", "java_probe.jsonl"))
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	scanner := bufio.NewScanner(file)
	scanner.Buffer(make([]byte, 1<<20), 1<<20)
	cases := 0
	for scanner.Scan() {
		var item [3]string
		if err := json.Unmarshal(scanner.Bytes(), &item); err != nil {
			t.Fatal(err)
		}
		kind, input, want := item[0], item[1], item[2]
		if got := probe(t, kind, input); got != want {
			t.Errorf("%s(%q) = %q, Java %q", kind, input, got, want)
		}
		cases++
	}
	if err := scanner.Err(); err != nil {
		t.Fatal(err)
	}
	if cases != javaProbeCases {
		t.Fatalf("用例 %d 条，应为 %d 条", cases, javaProbeCases)
	}
}

func valid(ok bool) string {
	if ok {
		return "OK"
	}
	return "INVALID"
}

func probe(t *testing.T, kind, input string) string {
	t.Helper()
	switch kind {
	case "extName":
		return extName(input)
	case "getName":
		return getName(input)
	case "validFileName":
		return valid(validateFileName(input) == nil)
	case "validPath":
		return valid(validatePath(input) == nil)
	case "validDir":
		return valid(isDirectoryValid(input))
	case "encodeSegment":
		return encodeURLPathSegment(input)
	case "encodePath":
		return encodeURLPath(input)
	case "decodePath":
		got, err := decodeURLPath(input)
		if err != nil {
			return "ERR IllegalArgumentException"
		}
		return got
	case "removeQuery":
		got, err := removeURLQuery(input)
		if err != nil {
			return "ERR " + err.Error()
		}
		// 相对地址拼进程的工作目录（hutool 回退到 new File(url).toURI()）：期望值里探针的工作目录换成了 {workdir}。
		// 输出里的工作目录已按路径段编码（空格等），前缀用同样编码后的工作目录比较，检出位置不影响结果
		dir, err := os.Getwd()
		if err != nil {
			t.Fatal(err)
		}
		if rest, ok := strings.CutPrefix(got, "file:"+rebuildPath(filepath.ToSlash(dir))+"/"); ok {
			got = "file:{workdir}/" + rest
		}
		return got
	case "fallback":
		return fallbackFilename(input)
	case "subAfterGet":
		_, after, _ := strings.Cut(input, "/get/")
		return after
	case "parseDb":
		config, err := parseStoredConfig(input)
		if err != nil {
			return javaError(err)
		}
		return marshal(t, config)
	}
	if storage, ok := strings.CutPrefix(kind, "toBean:"); ok {
		number, _ := strconv.Atoi(storage)
		var raw map[string]any
		decoder := json.NewDecoder(strings.NewReader(input))
		decoder.UseNumber()
		if err := decoder.Decode(&raw); err != nil {
			t.Fatal(err)
		}
		config, err := convertConfig(classOfStorage(number), raw)
		if err != nil {
			return javaError(err)
		}
		return marshal(t, config)
	}
	t.Fatalf("未知的用例类型 %s", kind)
	return ""
}

// javaError 把转换失败归到探针里 Java 的异常类名：数字格式错误是 NumberFormatException，其余是 IllegalArgumentException。
func javaError(err error) string {
	if strings.Contains(err.Error(), errNumberFormat.Error()) {
		return "ERR NumberFormatException"
	}
	return "ERR IllegalArgumentException"
}

func marshal(t *testing.T, value any) string {
	t.Helper()
	body, err := web.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	return string(body)
}
