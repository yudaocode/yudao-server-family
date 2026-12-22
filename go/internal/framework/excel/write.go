// Package excel Excel 导出与导入，对应 Java ExcelUtils（Apache Fesod Sheet）。只用标准库 archive/zip 与
// encoding/xml 读写 XLSX，不引入第三方库。
//
// 导出（Sheet → Write）：
//   - 文件是 XLSX，文件名沿用 Java 的 `.xls`；只有一个工作表、一行表头；
//   - 表头样式同 Fesod DefaultStyle：宋体 14 号加粗、25% 灰（POI 索引色 22）实心填充、细边框、水平垂直居中、
//     自动换行；内容单元格没有样式，日期另用数字格式 `yyyy-MM-dd HH:mm:ss`；
//   - 单元格类型按 Java 字段类型：Long 写文本（LongStringConverter）、Integer 写数值、LocalDateTime 写日期、
//     String 写文本、null 不写；
//   - 列宽同 ColumnWidthMatchStyleStrategy：表头与各单元格的 UTF-8 字节数加 2 取最大，上限 255，按 POI
//     `setColumnWidth(width * 256)` 写成 `<col width>` 的字符数；数值按 BigDecimal#toString、日期按
//     LocalDateTime#toString 计长度；
//   - 响应头 `Content-Disposition: attachment;filename=<URLEncoder 编码>`、
//     `Content-Type: application/vnd.ms-excel;charset=UTF-8`。整个文件在内存里生成后一次写出，生成失败时
//     按统一的 JSON 错误响应（Java 在写完之后才设置响应头，失败时同样是 JSON）。
package excel

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net/http"
	"strconv"
	"strings"
	"time"
	"unicode/utf16"
	"unicode/utf8"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/web"
)

const (
	contentType = "application/vnd.ms-excel;charset=UTF-8"
	// maxColumnWidth ColumnWidthMatchStyleStrategy.MAX_COLUMN_WIDTH。
	maxColumnWidth = 255
	// maxCellLength POI SpreadsheetVersion.EXCEL2007#getMaxTextLength：超过时 POI 抛 IllegalArgumentException。
	maxCellLength = 32767
)

// Download 导出接口的响应文档。
func Download() web.OperationOption {
	return web.Download("application/vnd.ms-excel")
}

type cellKind uint8

const (
	kindEmpty cellKind = iota
	kindText
	kindNumber
	kindDateTime
	kindDate
	kindBool
	kindDecimal
)

// Cell 导出的一个单元格。零值为空单元格（Java 字段为 null）。
type Cell struct {
	kind   cellKind
	text   string
	number int64
	time   time.Time
}

// Text Java String：文本单元格。
func Text(value string) Cell { return Cell{kind: kindText, text: value} }

// TextOf 可为 null 的 String。
func TextOf(value *string) Cell {
	if value == nil {
		return Cell{}
	}
	return Text(*value)
}

// Long Java Long：写成文本，避免 Excel 按双精度丢失精度（LongStringConverter）。
func Long[T ~int64](value T) Cell { return Text(strconv.FormatInt(int64(value), 10)) }

// LongOf 可为 null 的 Long。
func LongOf[T ~int64](value *T) Cell {
	if value == nil {
		return Cell{}
	}
	return Long(*value)
}

type integer interface {
	~int | ~int8 | ~int16 | ~int32 | ~int64
}

// Int Java Integer：数值单元格。
func Int[T integer](value T) Cell { return Cell{kind: kindNumber, number: int64(value)} }

// IntOf 可为 null 的 Integer。
func IntOf[T integer](value *T) Cell {
	if value == nil {
		return Cell{}
	}
	return Int(*value)
}

type dateTime interface {
	time.Time | web.Time
}

// DateTime Java LocalDateTime：日期单元格，按墙上时间（服务时区）写入。
func DateTime[T dateTime](value T) Cell { return Cell{kind: kindDateTime, time: time.Time(value)} }

// DateTimeOf 可为 null 的 LocalDateTime。
func DateTimeOf[T dateTime](value *T) Cell {
	if value == nil {
		return Cell{}
	}
	return DateTime(*value)
}

// Bool Java Boolean 以 Excel 布尔值写出。
func Bool(value bool) Cell {
	return Cell{kind: kindBool, text: strconv.FormatBool(value)}
}

func BoolOf(value *bool) Cell {
	if value == nil {
		return Cell{}
	}
	return Bool(*value)
}

// DecimalOf 保留数据库返回的十进制文本。写入前按 JSON 数值语法校验，避免向工作表拼入非数值内容。
func DecimalOf(value *json.Number) (Cell, error) {
	if value == nil {
		return Cell{}, nil
	}
	data, err := json.Marshal(value)
	if err != nil {
		return Cell{}, err
	}
	return Cell{kind: kindDecimal, text: string(data)}, nil
}

// DateOf 纯日期使用独立样式，不带时分秒。
func DateOf(value *web.LocalDate) Cell {
	if value == nil {
		return Cell{}
	}
	return Cell{kind: kindDate, time: time.Time(*value)}
}

// JSONList Java JsonConvert，无字典的多选字段按 JSON 数组写入。
func JSONList[T ~string | ~int32 | ~int64](values []T) (Cell, error) {
	if values == nil {
		return Cell{}, nil
	}
	raw, err := json.Marshal(values)
	if err != nil {
		return Cell{}, err
	}
	return Text(string(raw)), nil
}

// width 参与列宽计算的 UTF-8 字节数；空单元格不参与。
func (c Cell) width() (int, bool) {
	switch c.kind {
	case kindText, kindBool, kindDecimal:
		return len(c.text), true
	case kindNumber:
		return len(strconv.FormatInt(c.number, 10)), true
	case kindDate:
		return len(time.DateOnly), true
	case kindDateTime:
		return len(javaLocalDateTime(c.time)), true
	default:
		return 0, false
	}
}

// javaLocalDateTime LocalDateTime#toString：秒与纳秒都为 0 时省略秒，纳秒按 3、6、9 位输出。
func javaLocalDateTime(value time.Time) string {
	text := value.Format("2006-01-02T15:04")
	nanos := value.Nanosecond()
	if value.Second() == 0 && nanos == 0 {
		return text
	}
	text += fmt.Sprintf(":%02d", value.Second())
	switch {
	case nanos == 0:
	case nanos%1_000_000 == 0:
		text += fmt.Sprintf(".%03d", nanos/1_000_000)
	case nanos%1_000 == 0:
		text += fmt.Sprintf(".%06d", nanos/1_000)
	default:
		text += fmt.Sprintf(".%09d", nanos)
	}
	return text
}

// excelSerial POI DateUtil#getExcelDate（1900 日期系统）：墙上时间距 1899-12-30 的天数，时间部分精确到毫秒。
func excelSerial(value time.Time) float64 {
	day := time.Date(value.Year(), value.Month(), value.Day(), 0, 0, 0, 0, time.UTC)
	days := math.Round(day.Sub(time.Date(1899, 12, 30, 0, 0, 0, 0, time.UTC)).Hours() / 24)
	millis := ((value.Hour()*60+value.Minute())*60+value.Second())*1000 + value.Nanosecond()/1_000_000
	return days + float64(millis)/86_400_000
}

// Sheet 一个工作表的表头与数据，对应 ExcelUtils.write 的 sheetName、head、data。
type Sheet struct {
	Name    string
	Headers []string
	Rows    [][]Cell
}

// NewSheet 新建工作表。
func NewSheet(name string, headers ...string) *Sheet {
	return &Sheet{Name: name, Headers: headers}
}

// Add 追加一行，列数必须与表头相同。
func (s *Sheet) Add(cells ...Cell) {
	if len(cells) != len(s.Headers) {
		panic(fmt.Sprintf("Excel 行有 %d 列，表头有 %d 列", len(cells), len(s.Headers)))
	}
	s.Rows = append(s.Rows, cells)
}

// Write ExcelUtils#write：生成文件并以附件响应；生成失败时按系统异常响应 JSON。
func Write(c *gin.Context, filename string, sheet *Sheet) {
	content, err := sheet.XLSX()
	if err != nil {
		web.Fail(c, err)
		return
	}
	c.Header("Content-Disposition", "attachment;filename="+web.URLEncode(filename))
	c.Data(http.StatusOK, contentType, content)
}

// XLSX 生成 XLSX 文件的字节。单元格文本超过 32767 个字符时报错（POI 同样抛异常，响应为系统异常）。
func (s *Sheet) XLSX() ([]byte, error) {
	shared := newSharedStrings()
	sheetXML, err := s.sheetXML(shared)
	if err != nil {
		return nil, err
	}
	var buf bytes.Buffer
	archive := zip.NewWriter(&buf)
	parts := []struct{ name, content string }{
		{"[Content_Types].xml", contentTypesXML},
		{"_rels/.rels", rootRelsXML},
		{"xl/workbook.xml", workbookXML(s.Name)},
		{"xl/_rels/workbook.xml.rels", workbookRelsXML},
		{"xl/styles.xml", stylesXML},
		{"xl/sharedStrings.xml", shared.xml()},
		{"xl/worksheets/sheet1.xml", sheetXML},
	}
	for _, part := range parts {
		writer, err := archive.CreateHeader(&zip.FileHeader{Name: part.name, Method: zip.Deflate})
		if err != nil {
			return nil, err
		}
		if _, err := io.WriteString(writer, part.content); err != nil {
			return nil, err
		}
	}
	if err := archive.Close(); err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

// 样式编号（styles.xml 的 cellXfs 下标）。
const (
	styleHeader   = 1
	styleDateTime = 2
	styleDate     = 3
)

func (s *Sheet) sheetXML(shared *sharedStrings) (string, error) {
	widths := make([]int, len(s.Headers))
	var data strings.Builder
	writeRow := func(row int, cells []Cell, header bool) error {
		fmt.Fprintf(&data, `<row r="%d">`, row)
		for col, cell := range cells {
			if size, ok := cell.width(); ok {
				widths[col] = max(widths[col], min(size+2, maxColumnWidth))
			}
			ref := columnName(col) + strconv.Itoa(row)
			switch cell.kind {
			case kindText:
				if len(utf16.Encode([]rune(cell.text))) > maxCellLength {
					return fmt.Errorf("Excel 单元格 %s 的文本超过 %d 个字符", ref, maxCellLength)
				}
				style := ""
				if header {
					style = fmt.Sprintf(` s="%d"`, styleHeader)
				}
				fmt.Fprintf(&data, `<c r="%s"%s t="s"><v>%d</v></c>`, ref, style, shared.index(cell.text))
			case kindNumber:
				fmt.Fprintf(&data, `<c r="%s"><v>%d</v></c>`, ref, cell.number)
			case kindBool:
				value := 0
				if cell.text == "true" {
					value = 1
				}
				fmt.Fprintf(&data, `<c r="%s" t="b"><v>%d</v></c>`, ref, value)
			case kindDecimal:
				fmt.Fprintf(&data, `<c r="%s"><v>%s</v></c>`, ref, cell.text)
			case kindDate, kindDateTime:
				style := styleDateTime
				if cell.kind == kindDate {
					style = styleDate
				}
				fmt.Fprintf(&data, `<c r="%s" s="%d"><v>%s</v></c>`, ref, style,
					strconv.FormatFloat(excelSerial(cell.time), 'f', -1, 64))
			}
		}
		data.WriteString(`</row>`)
		return nil
	}
	headers := make([]Cell, len(s.Headers))
	for i, header := range s.Headers {
		headers[i] = Text(header)
	}
	if err := writeRow(1, headers, true); err != nil {
		return "", err
	}
	for i, row := range s.Rows {
		if err := writeRow(i+2, row, false); err != nil {
			return "", err
		}
	}

	var out strings.Builder
	out.WriteString(xmlHeader)
	out.WriteString(`<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">`)
	if len(s.Headers) > 0 {
		fmt.Fprintf(&out, `<dimension ref="A1:%s%d"/>`, columnName(len(s.Headers)-1), len(s.Rows)+1)
	}
	out.WriteString(`<sheetViews><sheetView workbookViewId="0"/></sheetViews><sheetFormatPr defaultRowHeight="15"/>`)
	if len(widths) > 0 {
		out.WriteString(`<cols>`)
		for col, width := range widths {
			fmt.Fprintf(&out, `<col min="%d" max="%d" width="%d" customWidth="1"/>`, col+1, col+1, width)
		}
		out.WriteString(`</cols>`)
	}
	out.WriteString(`<sheetData>`)
	out.WriteString(data.String())
	out.WriteString(`</sheetData></worksheet>`)
	return out.String(), nil
}

// columnName 列下标（从 0 开始）转列名：0 → A，26 → AA。
func columnName(index int) string {
	name := ""
	for index >= 0 {
		name = string(rune('A'+index%26)) + name
		index = index/26 - 1
	}
	return name
}

type sharedStrings struct {
	values []string
	seen   map[string]int
}

func newSharedStrings() *sharedStrings { return &sharedStrings{seen: map[string]int{}} }

func (s *sharedStrings) index(value string) int {
	if index, ok := s.seen[value]; ok {
		return index
	}
	s.seen[value] = len(s.values)
	s.values = append(s.values, value)
	return len(s.values) - 1
}

func (s *sharedStrings) xml() string {
	var out strings.Builder
	out.WriteString(xmlHeader)
	fmt.Fprintf(&out, `<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="%d" uniqueCount="%d">`,
		len(s.values), len(s.values))
	for _, value := range s.values {
		out.WriteString(`<si><t xml:space="preserve">`)
		out.WriteString(escapeText(value))
		out.WriteString(`</t></si>`)
	}
	out.WriteString(`</sst>`)
	return out.String()
}

// escapeText XML 转义；XML 1.0 不允许的控制字符按 OOXML 的 `_xHHHH_` 写出（POI 同样如此），文本里原有的
// `_xHHHH_` 写成 `_x005F_xHHHH_`，读取时还原为原文。
func escapeText(value string) string {
	var out strings.Builder
	for i := 0; i < len(value); {
		r, size := utf8.DecodeRuneInString(value[i:])
		switch {
		case r == '&':
			out.WriteString("&amp;")
		case r == '<':
			out.WriteString("&lt;")
		case r == '>':
			out.WriteString("&gt;")
		case r == '_' && isEscapeAt(value, i):
			out.WriteString("_x005F_")
		case r == '\t' || r == '\n' || r == '\r':
			out.WriteRune(r)
		case r < 0x20 || r == 0xFFFE || r == 0xFFFF || (r == utf8.RuneError && size == 1):
			fmt.Fprintf(&out, "_x%04X_", r&0xFFFF)
		default:
			out.WriteString(value[i : i+size])
		}
		i += size
	}
	return out.String()
}

// isEscapeAt value[i:] 是否以 `_xHHHH_` 开头。
func isEscapeAt(value string, i int) bool {
	if len(value)-i < 7 || value[i+1] != 'x' || value[i+6] != '_' {
		return false
	}
	_, err := strconv.ParseUint(value[i+2:i+6], 16, 16)
	return err == nil
}

func workbookXML(sheetName string) string {
	return xmlHeader + `<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" ` +
		`xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="` +
		escapeAttr(sheetName) + `" sheetId="1" r:id="rId1"/></sheets></workbook>`
}

func escapeAttr(value string) string {
	return strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;", `"`, "&quot;").Replace(value)
}

const xmlHeader = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>` + "\n"

const contentTypesXML = xmlHeader + `<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">` +
	`<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>` +
	`<Default Extension="xml" ContentType="application/xml"/>` +
	`<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>` +
	`<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>` +
	`<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>` +
	`<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>` +
	`</Types>`

const rootRelsXML = xmlHeader + `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">` +
	`<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>` +
	`</Relationships>`

const workbookRelsXML = xmlHeader + `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">` +
	`<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>` +
	`<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>` +
	`<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>` +
	`</Relationships>`

// stylesXML cellXfs：0 默认，1 表头（Fesod DefaultStyle#headCellStyle），2 日期时间，3 日期。
const stylesXML = xmlHeader + `<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">` +
	`<numFmts count="2"><numFmt numFmtId="164" formatCode="yyyy\-mm\-dd\ hh:mm:ss"/><numFmt numFmtId="165" formatCode="yyyy-MM-dd"/></numFmts>` +
	`<fonts count="2"><font><sz val="11"/><name val="Calibri"/><family val="2"/></font>` +
	`<font><b/><sz val="14"/><name val="宋体"/></font></fonts>` +
	`<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>` +
	`<fill><patternFill patternType="solid"><fgColor indexed="22"/></patternFill></fill></fills>` +
	`<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border>` +
	`<border><left style="thin"><color indexed="8"/></left><right style="thin"><color indexed="8"/></right>` +
	`<top style="thin"><color indexed="8"/></top><bottom style="thin"><color indexed="8"/></bottom><diagonal/></border></borders>` +
	`<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>` +
	`<cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>` +
	`<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1">` +
	`<alignment horizontal="center" vertical="center" wrapText="1"/><protection locked="1"/></xf>` +
	`<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/><xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>` +
	`<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>` +
	`</styleSheet>`
