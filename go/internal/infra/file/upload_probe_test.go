package file

import (
	"archive/zip"
	"bufio"
	"bytes"
	"compress/gzip"
	"errors"
	"io"
	"net/http/httptest"
	"os"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/file/filetype"
)

// TestUploadAndAttachmentMatchJava 期望来自 output/go/file-probe/UploadProbe.java（tika-core 3.3.1、hutool 5.8.48、
// JDK 17.0.17；最初用 hutool 5.8.47 生成，5.8.48 复跑逐字节相同）对 filetype/testdata/corpus.zip 的 377 份语料各配 59 个文件名的实跑（testdata/upload_probe.tsv.gz）：
//   - upload：按头部内容与文件名识别的类型、FileServiceImpl#validateContentType 是否放行、appendExtension 后的文件名；
//   - attach：FileTypeUtils#writeAttachment 选定的 Content-Type、inline/attachment 与是否加 CSP sandbox。
func TestUploadAndAttachmentMatchJava(t *testing.T) {
	corpus := readCorpus(t)
	raw, err := os.ReadFile("testdata/upload_probe.tsv.gz")
	if err != nil {
		t.Fatal(err)
	}
	reader, err := gzip.NewReader(bytes.NewReader(raw))
	if err != nil {
		t.Fatal(err)
	}
	scanner := bufio.NewScanner(reader)
	cases := 0
	for scanner.Scan() {
		fields := strings.Split(scanner.Text(), "\t")
		if len(fields) != 4 {
			t.Fatalf("行格式不对: %q", scanner.Text())
		}
		data, ok := corpus[fields[0]]
		if !ok {
			t.Fatalf("语料 %s 不在 corpus.zip 里", fields[0])
		}
		name := fields[1]
		head := data
		if len(head) > filetype.DetectLimit {
			head = head[:filetype.DetectLimit]
		}
		if got := uploadResult(head, name); got != fields[2] {
			t.Errorf("upload %s %q = %q, Java %q", fields[0], name, got, fields[2])
		}
		if got := attachResult(t, data, name); got != fields[3] {
			t.Errorf("attach %s %q = %q, Java %q", fields[0], name, got, fields[3])
		}
		cases++
	}
	if err := scanner.Err(); err != nil {
		t.Fatal(err)
	}
	// 377 份语料各配 59 个文件名：读取中断或文件被截短时测试失败，而不是少比对几条
	if cases != 377*59 {
		t.Fatalf("用例 %d 条，应为 %d 条", cases, 377*59)
	}
}

func readCorpus(t *testing.T) map[string][]byte {
	t.Helper()
	archive, err := zip.OpenReader("filetype/testdata/corpus.zip")
	if err != nil {
		t.Fatal(err)
	}
	defer archive.Close()
	corpus := map[string][]byte{}
	for _, entry := range archive.File {
		file, err := entry.Open()
		if err != nil {
			t.Fatal(err)
		}
		data, err := io.ReadAll(file)
		_ = file.Close()
		if err != nil {
			t.Fatal(err)
		}
		corpus[entry.Name[strings.LastIndex(entry.Name, "/")+1:]] = data
	}
	return corpus
}

func uploadResult(head []byte, name string) string {
	fileType := filetype.Detect(head, &name)
	if err := validateContentType(fileType, name); err != nil {
		var service *exception.ServiceError
		if errors.As(err, &service) && service.Code == enums.FileTypeNotAllowed.Code {
			return fileType + " NOT_ALLOWED"
		}
		return fileType + " ERR " + err.Error()
	}
	return fileType + " OK " + appendExtension(name, fileType)
}

func attachResult(t *testing.T, data []byte, name string) string {
	t.Helper()
	recorder := httptest.NewRecorder()
	c, _ := gin.CreateTestContext(recorder)
	c.Request = httptest.NewRequest("GET", "/", nil)
	writeAttachment(c, name, bytes.NewReader(data))
	if !bytes.Equal(recorder.Body.Bytes(), data) {
		t.Fatalf("attach %q 输出的内容与原文不同", name)
	}
	header := recorder.Header()
	disposition, _, _ := strings.Cut(header.Get("Content-Disposition"), ";")
	// 探针直接调用 FileTypeUtils，不经过设置响应编码的过滤器，期望值里没有字符集
	contentType, ok := strings.CutSuffix(header.Get("Content-Type"), ";charset=UTF-8")
	if !ok {
		t.Fatalf("attach %q 的 Content-Type 没有字符集: %q", name, contentType)
	}
	result := contentType + " " + disposition
	if header.Get("Content-Security-Policy") == "sandbox" {
		result += " sandbox"
	}
	if header.Get("X-Content-Type-Options") != "nosniff" {
		t.Fatalf("attach %q 缺少 X-Content-Type-Options", name)
	}
	return result
}

func TestContentDisposition(t *testing.T) {
	cases := []struct{ filename, want string }{
		{"a.png", `inline;filename="a.png";filename*=UTF-8''a.png`},
		{"中文 a.png", `inline;filename="__ a.png";filename*=UTF-8''%E4%B8%AD%E6%96%87%20a.png`},
		{`a"b\c.png`, `inline;filename="a\"b\\c.png";filename*=UTF-8''a%22b%5Cc.png`},
		{"\U0001F600.png", `inline;filename="__.png";filename*=UTF-8''%F0%9F%98%80.png`},
		{"", `inline;filename="download";filename*=UTF-8''`},
	}
	for _, c := range cases {
		if got := contentDisposition("inline", c.filename); got != c.want {
			t.Errorf("contentDisposition(%q) = %q, want %q", c.filename, got, c.want)
		}
	}
}
