package excel

import (
	"archive/zip"
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/dict"
	"yudao-server-family/go/internal/framework/web"
)

func unzip(t *testing.T, content []byte) map[string]string {
	t.Helper()
	archive, err := zip.NewReader(bytes.NewReader(content), int64(len(content)))
	if err != nil {
		t.Fatal(err)
	}
	files := map[string]string{}
	for _, file := range archive.File {
		reader, err := file.Open()
		if err != nil {
			t.Fatal(err)
		}
		data, _ := io.ReadAll(reader)
		_ = reader.Close()
		files[file.Name] = string(data)
	}
	return files
}

func TestJavaFormats(t *testing.T) {
	cases := map[time.Time]string{
		time.Date(2026, 1, 2, 3, 4, 0, 0, time.UTC):           "2026-01-02T03:04",
		time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC):           "2026-01-02T03:04:05",
		time.Date(2026, 1, 2, 3, 4, 0, 120_000_000, time.UTC): "2026-01-02T03:04:00.120",
		time.Date(2026, 1, 2, 3, 4, 5, 123_456_000, time.UTC): "2026-01-02T03:04:05.123456",
		time.Date(2026, 1, 2, 3, 4, 5, 123_456_789, time.UTC): "2026-01-02T03:04:05.123456789",
	}
	for value, want := range cases {
		if got := javaLocalDateTime(value); got != want {
			t.Errorf("javaLocalDateTime(%v) = %q，期望 %q", value, got, want)
		}
	}
	// POI DateUtil#getExcelDate：1900-03-01 为 61，时间部分按毫秒
	if got := excelSerial(time.Date(1900, 3, 1, 0, 0, 0, 0, time.UTC)); got != 61 {
		t.Errorf("1900-03-01 = %v", got)
	}
	if got := excelSerial(time.Date(2026, 12, 8, 12, 0, 0, 0, time.FixedZone("CST", 8*3600))); got != 46364.5 {
		t.Errorf("2026-12-08 12:00 = %v", got)
	}
	for index, want := range map[int]string{0: "A", 25: "Z", 26: "AA", 701: "ZZ", 702: "AAA"} {
		if got := columnName(index); got != want {
			t.Errorf("columnName(%d) = %q", index, got)
		}
		if got, ok := columnIndex(want + "12"); !ok || got != index {
			t.Errorf("columnIndex(%s12) = %d", want, got)
		}
	}
}

func TestWriteCellsStylesAndWidths(t *testing.T) {
	id := int64(9007199254740993)
	sheet := NewSheet("数据 & <列表>", "编号", "名称", "状态", "创建时间")
	sheet.Add(LongOf(&id), Text("a\x01_x0041_<b>"), Int(int8(1)), DateTime(time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)))
	sheet.Add(Cell{}, Text(strings.Repeat("长", 100)), IntOf[int](nil), DateTimeOf[time.Time](nil))
	content, err := sheet.XLSX()
	if err != nil {
		t.Fatal(err)
	}
	files := unzip(t, content)
	if !strings.Contains(files["xl/workbook.xml"], `name="数据 &amp; &lt;列表&gt;"`) {
		t.Errorf("工作表名 %s", files["xl/workbook.xml"])
	}
	sheetXML := files["xl/worksheets/sheet1.xml"]
	// 编号：表头 6 字节、值 16 字节 → 18；名称：300 字节 → 255 封顶；状态：6 → 8；创建时间：12 与 19 → 21
	for _, want := range []string{`<col min="1" max="1" width="18" customWidth="1"/>`,
		`<col min="2" max="2" width="255" customWidth="1"/>`, `<col min="3" max="3" width="8" customWidth="1"/>`,
		`<col min="4" max="4" width="21" customWidth="1"/>`, `<dimension ref="A1:D3"/>`,
		`<c r="A1" s="1" t="s">`, `<c r="C2"><v>1</v></c>`, `<c r="D2" s="2"><v>46024.12783564815</v></c>`,
		`<row r="3"><c r="B3" t="s">`} {
		if !strings.Contains(sheetXML, want) {
			t.Errorf("工作表缺少 %s：%s", want, sheetXML)
		}
	}
	if strings.Contains(sheetXML, `r="A3"`) || strings.Contains(sheetXML, `r="C3"`) {
		t.Errorf("null 不应写单元格：%s", sheetXML)
	}
	if !strings.Contains(files["xl/sharedStrings.xml"], `a_x0001__x005F_x0041_&lt;b&gt;`) {
		t.Errorf("共享字符串转义 %s", files["xl/sharedStrings.xml"])
	}

	// 写出的文件能读回：Long 为文本、控制字符与 _xHHHH_ 原文还原
	rows, err := Read(content)
	if err != nil {
		t.Fatal(err)
	}
	if len(rows) != 2 {
		t.Fatalf("读回 %d 行", len(rows))
	}
	if got := rows[0].String("名称"); got == nil || *got != "a\x01_x0041_<b>" {
		t.Errorf("名称 = %v", got)
	}
	if got, err := rows[0].Long("编号"); err != nil || *got != id {
		t.Errorf("编号 = %v, %v", got, err)
	}
	if got := rows[0].String("状态"); got == nil || *got != "1" {
		t.Errorf("状态 = %v", got)
	}
	if rows[0].Text("状态") != nil {
		t.Error("数值单元格不应作为字典原文")
	}
	if got, err := rows[1].Long("编号"); err != nil || got != nil {
		t.Errorf("空编号 = %v, %v", got, err)
	}
}

func TestCellTooLong(t *testing.T) {
	sheet := NewSheet("数据", "内容")
	sheet.Add(Text(strings.Repeat("😀", 16384)))
	if _, err := sheet.XLSX(); err == nil {
		t.Fatal("超过 32767 个 UTF-16 码元应报错")
	}
}

func TestWriteResponse(t *testing.T) {
	gin.SetMode(gin.TestMode)
	recorder := httptest.NewRecorder()
	c, _ := gin.CreateTestContext(recorder)
	sheet := NewSheet("数据", "名称")
	sheet.Add(Text("x"))
	Write(c, "API 访问日志.xls", sheet)
	if recorder.Code != http.StatusOK {
		t.Fatal(recorder.Code)
	}
	// 固定 Java 的导出响应没有这两个头（ExcelUtils#write 在响应提交之后才设置）
	for _, name := range []string{"Content-Disposition", "Content-Type"} {
		if got, ok := recorder.Header()[name]; ok && len(got) > 0 {
			t.Errorf("%s = %q，应没有", name, got)
		}
	}
	if !bytes.HasPrefix(recorder.Body.Bytes(), []byte("PK\x03\x04")) {
		t.Error("响应体应是 xlsx")
	}
}

// TestWriteResponseNoSniff 真实的 net/http 也不能按内容补 Content-Type。
func TestWriteResponseNoSniff(t *testing.T) {
	gin.SetMode(gin.TestMode)
	engine := gin.New()
	engine.GET("/x", func(c *gin.Context) {
		sheet := NewSheet("数据", "名称")
		sheet.Add(Text("x"))
		Write(c, "x.xls", sheet)
	})
	server := httptest.NewServer(engine)
	defer server.Close()
	response, err := http.Get(server.URL + "/x")
	if err != nil {
		t.Fatal(err)
	}
	defer response.Body.Close()
	if _, ok := response.Header["Content-Type"]; ok {
		t.Errorf("Content-Type = %q，应没有", response.Header.Get("Content-Type"))
	}
}

// buildXLSX 手工拼一个工作簿：各工作表的 sheetData 内容按顺序给出。
func buildXLSX(t *testing.T, shared []string, sheets ...string) []byte {
	t.Helper()
	var buf bytes.Buffer
	archive := zip.NewWriter(&buf)
	write := func(name, content string) {
		writer, err := archive.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		_, _ = io.WriteString(writer, content)
	}
	ns := `xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"`
	write("_rels/.rels", rootRelsXML)
	var book, rels strings.Builder
	book.WriteString(`<workbook ` + ns + ` xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>`)
	rels.WriteString(`<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">`)
	for i, data := range sheets {
		n := string(rune('1' + i))
		book.WriteString(`<sheet name="S` + n + `" sheetId="` + n + `" r:id="rId` + n + `"/>`)
		rels.WriteString(`<Relationship Id="rId` + n + `" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="/xl/worksheets/s` + n + `.xml"/>`)
		write("xl/worksheets/s"+n+".xml", `<worksheet `+ns+`><sheetData>`+data+`</sheetData></worksheet>`)
	}
	book.WriteString(`</sheets></workbook>`)
	rels.WriteString(`</Relationships>`)
	write("xl/workbook.xml", book.String())
	write("xl/_rels/workbook.xml.rels", rels.String())
	var sst strings.Builder
	sst.WriteString(`<sst ` + ns + `>`)
	for _, value := range shared {
		sst.WriteString(value)
	}
	sst.WriteString(`</sst>`)
	write("xl/sharedStrings.xml", sst.String())
	if err := archive.Close(); err != nil {
		t.Fatal(err)
	}
	return buf.Bytes()
}

func TestReadSheetsHeadersAndCellTypes(t *testing.T) {
	shared := []string{`<si><t>登录名称</t></si>`, `<si><r><t>部门</t></r><r><t>编号</t></r><rPh><t>ぶ</t></rPh></si>`,
		`<si><t xml:space="preserve">  yunai  </t></si>`, `<si><t>男</t></si>`, `<si><t>   </t></si>`}
	first := `<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="inlineStr"><is><t>性别</t></is></c>` +
		`<c r="D1" t="inlineStr"><is><t>登录名称</t></is></c></row>` +
		`<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>1.9E1</v></c><c r="C2" t="s"><v>3</v></c><c r="D2" t="str"><v>second</v></c></row>` +
		`<row r="3"><c r="A3" t="s"><v>4</v></c></row>` +
		`<row r="5"><c t="b"><v>1</v></c><c><v>0.000123</v></c><c t="inlineStr"><is><t>15601691300</t></is></c></row>`
	// 第二个工作表的表头与第一个不同；只有表头的工作表没有数据
	second := `<row r="1"><c r="B1" t="inlineStr"><is><t>登录名称</t></is></c></row><row r="2"><c r="B2" t="inlineStr"><is><t>other</t></is></c></row>`
	rows, err := Read(buildXLSX(t, shared, first, second, `<row r="1"><c r="A1" t="inlineStr"><is><t>x</t></is></c></row>`))
	if err != nil {
		t.Fatal(err)
	}
	if len(rows) != 3 {
		t.Fatalf("读到 %d 行（应跳过空行与只有空白的行）", len(rows))
	}
	text := func(value *string) string {
		if value == nil {
			return "<nil>"
		}
		return *value
	}
	// 同名表头取第一列；文本去首尾空白
	if got := text(rows[0].String("登录名称")); got != "yunai" {
		t.Errorf("登录名称 = %q", got)
	}
	if got, err := rows[0].Long("部门编号"); err != nil || *got != 19 {
		t.Errorf("部门编号 = %v, %v", got, err)
	}
	if got := text(rows[0].Text("性别")); got != "男" {
		t.Errorf("性别 = %q", got)
	}
	if got := text(rows[1].String("登录名称")); got != "true" {
		t.Errorf("布尔 = %q", got)
	}
	if got := text(rows[1].String("部门编号")); got != "0.000123" {
		t.Errorf("小数 = %q", got)
	}
	if _, err := rows[1].Long("性别"); err != nil {
		t.Errorf("文本数字转 Long：%v", err)
	}
	if got := text(rows[2].String("登录名称")); got != "other" {
		t.Errorf("第二个工作表 = %q", got)
	}
	if got, err := rows[2].Long("部门编号"); err != nil || got != nil {
		t.Errorf("缺列 = %v, %v", got, err)
	}

	// 文本转 Long 只取整数部分（固定 Java 实跑：xlsx 的文本「100.0」、全角「１００」都导入为 100）
	decimal := buildXLSX(t, nil, `<row r="1"><c r="A1" t="inlineStr"><is><t>部门编号</t></is></c></row><row r="2"><c r="A2" t="inlineStr"><is><t>100.0</t></is></c></row>`)
	rows, err = Read(decimal)
	if err != nil {
		t.Fatal(err)
	}
	if got, err := rows[0].Long("部门编号"); err != nil || *got != 100 {
		t.Errorf("文本 100.0 = %v, %v", got, err)
	}
}

// TestReadCSV 期望值都是固定 Java 9be291b8 的 ExcelUtils.read 实跑输出（列为 a、b 两个 String 和 n 一个 Long，
// 样本与程序在 output/rust-opus56/csv-probe）；`-` 为 null，每行一个 `[a|b|n]`。
func TestReadCSV(t *testing.T) {
	for _, c := range []struct{ content, want string }{
		{"a,b\n", ""},
		{"a,b,n\nx,y,1", "[x|y|1]"},
		{"\xEF\xBB\xBFa,b\n1,2", "[1|2|-]"},
		{" a , b \n1,2", "[1|2|-]"},
		{"a,a,b\n1,2,3", "[1|3|-]"},
		{"b,a\n1,2", "[2|1|-]"},
		{"a,b,n\n1", "[1|-|-]"},
		{"a,b\n,\n,,\n \n", "[-|-|-][-|-|-][-|-|-]"},
		{"a,b\n\"\"", "[-|-|-]"},
		{"a,b\n\",\"", "[,|-|-]"},
		{"a,b\na\"a", "[a\"a|-|-]"},
		{"a,b\na\n\n\r\na", "[a|-|-][a|-|-]"},
		{"a,b\n\"a\" ,a", "[a|a|-]"},
		{"a,b\n\"a\"a", "错误"},
		{"a,b\na\n\"a", "[a|-|-]"},
		{"a,b,n\nx,y,\" 5 \"", "[x|y|5]"},
		{"a,b,n\nx,y,\"-1.9\"", "[x|y|-1]"},
		{"a,b,n\nx,y,\"1E+2\"", "[x|y|100]"},
		{"a,b,n\nx,y,\"１２\"", "[x|y|12]"},
		{"a,b,n\nx,y,\".5\"", "[x|y|0]"},
		{"a,b,n\nx,y,\"9223372036854775808\"", "[x|y|-9223372036854775808]"},
		{"a,b,n\nx,y,\"1e99999999999\"", "错误"},
		{"a,b,n\nx,y,\"0x10\"", "错误"},
		{"a,b,n\nx,y,\"1 2\"", "错误"},
		{"a,b,n\nx,y,\".\"", "错误"},
	} {
		if got := formatRows(Read([]byte(c.content))); got != c.want {
			t.Errorf("%q = %s，应为 %s", c.content, got, c.want)
		}
	}
}

// formatRows 按 a、b、n 三列列出各行；读取或转换失败时为「错误」。
func formatRows(rows []Row, err error) string {
	if err != nil {
		return "错误"
	}
	text := func(value *string) string {
		if value == nil {
			return "-"
		}
		return *value
	}
	var b strings.Builder
	for _, row := range rows {
		number := "-"
		value, err := row.Long("n")
		if err != nil {
			return "错误"
		}
		if value != nil {
			number = strconv.FormatInt(*value, 10)
		}
		b.WriteString("[" + text(row.String("a")) + "|" + text(row.String("b")) + "|" + number + "]")
	}
	return b.String()
}

func TestReadRejectsBrokenFiles(t *testing.T) {
	if rows, err := Read(nil); err != nil || rows != nil {
		t.Errorf("空文件 = %v, %v", rows, err)
	}
	if _, err := Read([]byte("\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1 xls")); err != ErrUnsupportedFormat {
		t.Errorf("xls = %v", err)
	}
	if _, err := Read([]byte("PK\x03\x04 not a zip")); err == nil {
		t.Error("坏 zip 应报错")
	}
	// 第二个工作表结束标签不匹配：整体失败
	good := `<row r="1"><c r="A1" t="inlineStr"><is><t>a</t></is></c></row>`
	if _, err := Read(buildXLSX(t, nil, good, `<row r="1"><c r="A1"><v>1</v></row></c>`)); err == nil {
		t.Error("坏工作表应整体报错")
	}
	if _, err := Read(buildXLSX(t, nil, `<row r="1"><c r="A1" t="s"><v>7</v></c></row>`)); err == nil {
		t.Error("共享字符串越界应报错")
	}
	// 压缩比超过 100 倍
	var buf bytes.Buffer
	archive := zip.NewWriter(&buf)
	writer, _ := archive.Create("xl/media/big.bin")
	_, _ = writer.Write(make([]byte, 2<<20))
	_ = archive.Close()
	if _, err := Read(buf.Bytes()); err == nil || !strings.Contains(err.Error(), "压缩比") {
		t.Errorf("压缩比 = %v", err)
	}
}

type fakeDicts map[string][]dict.DictData

func (f fakeDicts) GetDictDataList(_ context.Context, dictType string) ([]dict.DictData, error) {
	return f[dictType], nil
}

func TestDicts(t *testing.T) {
	dicts := dict.NewDicts(context.Background(), fakeDicts{
		"status": {{Value: "0", Label: "开启"}, {Value: "1", Label: "关闭"}, {Value: "1", Label: "重复"}},
		"bool":   {{Value: "true", Label: "是"}, {Value: "x", Label: "非整数"}},
	})
	one := int8(1)
	for _, c := range []struct {
		dictType string
		value    any
		want     string
	}{{"status", &one, "关闭"}, {"status", 0, "开启"}, {"status", 9, ""}, {"bool", true, "是"}} {
		cell, err := DictCell(dicts, c.dictType, c.value)
		if err != nil || cell != Text(c.want) {
			t.Errorf("%s %v = %+v, %v", c.dictType, c.value, cell, err)
		}
	}
	if cell, err := DictCell(dicts, "status", (*int)(nil)); err != nil || cell != (Cell{}) {
		t.Errorf("null = %+v, %v", cell, err)
	}
	label := "重复"
	if got, err := DictInt(dicts, "status", &label); err != nil || *got != 1 {
		t.Errorf("重复 = %v, %v", got, err)
	}
	unknown := "无"
	if got, err := DictInt(dicts, "status", &unknown); err != nil || got != nil {
		t.Errorf("未知标签 = %v, %v", got, err)
	}
	bad := "非整数"
	if _, err := DictInt(dicts, "bool", &bad); err == nil {
		t.Error("非整数的字典值应报错")
	}
}

func TestGeneratedExportCells(t *testing.T) {
	value := json.Number("123.4500")
	number, err := DecimalOf(&value)
	if err != nil {
		t.Fatal(err)
	}
	invalid := json.Number("<v>7</v>")
	if _, err := DecimalOf(&invalid); err == nil {
		t.Fatal("无效数值不能写入 XML")
	}
	date := web.LocalDate(time.Date(2026, 1, 2, 0, 0, 0, 0, time.UTC))
	sheet := NewSheet("数据", "布尔", "价格", "日期")
	sheet.Add(Bool(true), number, DateOf(&date))
	content, err := sheet.XLSX()
	if err != nil {
		t.Fatal(err)
	}
	xml := unzip(t, content)["xl/worksheets/sheet1.xml"]
	for _, want := range []string{`<c r="A2" t="b"><v>1</v></c>`, `<c r="B2"><v>123.4500</v></c>`, `<c r="C2" s="3"><v>46024</v></c>`} {
		if !strings.Contains(xml, want) {
			t.Errorf("缺少 %s：%s", want, xml)
		}
	}
	dicts := dict.NewDicts(context.Background(), fakeDicts{"status": {{Value: "0", Label: "启用"}, {Value: "1", Label: "禁用"}}})
	for _, tc := range []struct {
		values []web.Long
		want   Cell
	}{
		{nil, Cell{}}, {[]web.Long{0, 1}, Text("启用、禁用")}, {[]web.Long{0, 2}, Text("")},
	} {
		got, err := MultiDictCell(dicts, "status", tc.values)
		if err != nil || got != tc.want {
			t.Errorf("多选字典 %v = %+v %v", tc.values, got, err)
		}
	}
	if got, err := JSONList([]string{"a", "b"}); err != nil || got != Text(`["a","b"]`) {
		t.Errorf("集合 = %+v %v", got, err)
	}
}

func TestErrorCellsAreNotBlank(t *testing.T) {
	for _, code := range []string{"#N/A", "#DIV/0!"} {
		body := `<row r="1"><c r="A1" t="inlineStr"><is><t>名称</t></is></c></row><row r="2"><c r="A2" t="e"><v>` + code + `</v></c></row>`
		rows, err := Read(buildXLSX(t, nil, body))
		if err != nil || len(rows) != 1 {
			t.Fatalf("%s: %d 行，%v", code, len(rows), err)
		}
		if got := rows[0].String("名称"); got == nil || *got != code {
			t.Errorf("String 字段应保留 %s", code)
		}
		if _, err := rows[0].Long("名称"); err == nil {
			t.Errorf("Long 字段应拒绝 %s", code)
		}
	}
}
