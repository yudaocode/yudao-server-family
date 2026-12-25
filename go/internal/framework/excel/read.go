package excel

import (
	"archive/zip"
	"bytes"
	"encoding/xml"
	"errors"
	"fmt"
	"io"
	"math"
	"math/big"
	"path"
	"strconv"
	"strings"
	"unicode/utf8"

	"yudao-server-family/go/internal/framework/web"
)

// 导入（Read）：对应 ExcelUtils#read(file, head)。同 Fesod 按文件头识别 XLSX、XLS，其它内容都按 CSV 读（csv.go）；不支持
// XLS（BIFF）。以下是 XLSX 的规则：读取全部工作表（不含图表页），每个工作表第一行为表头，按表头文字
// （去首尾空白，同名时取第一列）匹配列，跳过空行；文本按 Java String#trim 去首尾空白（Fesod autoTrim），去完为空按
// 空单元格。任何一个工作表解析失败都整体报错，调用方在解析成功之后才写库。
//
// 压缩包逐条目解压检查：实际解压总量不超过 MaxUnzippedBytes，单个条目解压超过 100 KB 后
// 压缩比不超过 100 倍（POI ZipSecureFile 的最小压缩比 0.01）；`.xml`、`.rels` 条目按严格 XML 检查（结束标签与
// 嵌套不对即失败，同 Java SAX）。

const (
	// MaxUnzippedBytes 导入文件解压后的总字节上限（Java 没有总量上限，与 Rust 一致）。
	MaxUnzippedBytes = 256 << 20
	// zipGraceEntryBytes POI ZipSecureFile：条目解压超过这个字节数后才检查压缩比。
	zipGraceEntryBytes = 100 << 10
	// zipMaxInflateRatio POI ZipSecureFile.MIN_INFLATE_RATIO = 0.01。
	zipMaxInflateRatio = 100
)

// ErrUnsupportedFormat 内容是 XLS（BIFF），Java Fesod 能读。
var ErrUnsupportedFormat = errors.New("不支持 xls（BIFF）格式的 Excel 文件")

// Fesod ExcelTypeEnum 识别 XLSX、XLS 的文件头（POI FileMagic）。
var (
	xlsxMagic = []byte("PK\x03\x04")
	xlsMagic  = []byte("\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1")
)

type valueKind uint8

const (
	valueEmpty valueKind = iota
	valueString
	valueNumber
	valueBool
	valueError
)

type cellValue struct {
	kind valueKind
	text string // 文本；数值为 <v> 原文；布尔为 "true"/"false"
}

// Row 导入的一行。
type Row struct {
	columns map[string]int
	cells   []cellValue
}

func (r Row) cell(header string) cellValue {
	index, ok := r.columns[header]
	if !ok || index >= len(r.cells) {
		return cellValue{}
	}
	return r.cells[index]
}

// String Java String 字段：文本原样，数值按 BigDecimal#toPlainString（整数不带小数点），布尔为 true/false；
// 空单元格为 nil。
func (r Row) String(header string) *string {
	cell := r.cell(header)
	switch cell.kind {
	case valueString, valueBool, valueError:
		return &cell.text
	case valueNumber:
		text := plainNumber(cell.text)
		return &text
	default:
		return nil
	}
}

// Text 字典列的原文：只取文本单元格（Fesod ReadCellData#getStringValue，数值与布尔单元格为 nil）。
func (r Row) Text(header string) *string {
	cell := r.cell(header)
	if cell.kind != valueString {
		return nil
	}
	return &cell.text
}

// Long Java Long 字段：数值与文本都取整数部分（BigDecimal#longValue），文本见 parseLong；无法转换时报错
// （Fesod 抛 ExcelDataConvertException，Java 按系统异常响应）。
func (r Row) Long(header string) (*int64, error) {
	cell := r.cell(header)
	switch cell.kind {
	case valueEmpty:
		return nil, nil
	case valueNumber:
		value, ok := new(big.Float).SetPrec(200).SetString(cell.text)
		if !ok {
			return nil, fmt.Errorf("Excel 列「%s」的值(%s) 不能转换为 Long", header, cell.text)
		}
		integer, _ := value.Int(nil)
		result := integer.Int64() // BigDecimal#longValue 超出范围时取低 64 位
		return &result, nil
	case valueError:
		return nil, fmt.Errorf("Excel 列「%s」的错误值不能转换为 Long", header)
	case valueString:
		result, ok := parseLong(cell.text)
		if !ok {
			return nil, fmt.Errorf("Excel 列「%s」的值(%s) 不能转换为 Long", header, cell.text)
		}
		return &result, nil
	default:
		return nil, fmt.Errorf("Excel 列「%s」的布尔值不能转换为 Long", header)
	}
}

// parseLong Fesod NumberUtils#parseLong：new BigDecimal(text).longValue()，接受小数、科学计数法与各种文字的十进制数字，
// 只取整数部分，超出范围时取低 64 位。
func parseLong(text string) (int64, bool) {
	var exponent int64
	if at := strings.IndexAny(text, "eE"); at >= 0 {
		digits, negative := cutSign(text[at+1:])
		if digits == "" {
			return 0, false
		}
		for _, r := range digits {
			digit, ok := web.JavaDigit(r)
			if exponent = exponent*10 + int64(digit); !ok || exponent > math.MaxInt32 {
				return 0, false
			}
		}
		if negative {
			exponent = -exponent
		}
		text = text[:at]
	}
	number, negative := cutSign(text)
	integer, fraction, _ := strings.Cut(number, ".")
	var digits []int64
	for _, r := range integer + fraction {
		digit, ok := web.JavaDigit(r)
		if !ok {
			return 0, false
		}
		digits = append(digits, int64(digit))
	}
	scale := int64(utf8.RuneCountInString(fraction)) - exponent
	if len(digits) == 0 || scale > math.MaxInt32 || scale < math.MinInt32 {
		return 0, false
	}
	if scale <= -64 {
		return 0, true // 末尾 64 个以上的 0，低 64 位全是 0
	}
	var value int64
	for i := int64(0); i < int64(len(digits))-scale; i++ {
		value *= 10
		if i < int64(len(digits)) {
			value += digits[i]
		}
	}
	if negative {
		value = -value
	}
	return value, true
}

func cutSign(text string) (rest string, negative bool) {
	if rest, ok := strings.CutPrefix(text, "-"); ok {
		return rest, true
	}
	return strings.TrimPrefix(text, "+"), false
}

// plainNumber BigDecimal#toPlainString（XLSX 的 <v> 原文按 BigDecimal 解析）。
func plainNumber(raw string) string {
	value, ok := new(big.Float).SetPrec(200).SetString(raw)
	if !ok {
		return raw
	}
	if value.IsInt() {
		integer, _ := value.Int(nil)
		return integer.String()
	}
	text := value.Text('f', -1)
	return text
}

// Read ExcelUtils#read(file, head)：内容为空时返回空列表。
func Read(content []byte) ([]Row, error) {
	if len(content) == 0 {
		return nil, nil
	}
	if bytes.HasPrefix(content, xlsMagic) {
		return nil, ErrUnsupportedFormat
	}
	if !bytes.HasPrefix(content, xlsxMagic) {
		return readCSV(content)
	}
	archive, err := zip.NewReader(bytes.NewReader(content), int64(len(content)))
	if err != nil {
		return nil, fmt.Errorf("Excel 文件不是合法的 xlsx: %w", err)
	}
	entries, err := checkPackage(archive)
	if err != nil {
		return nil, err
	}
	shared, err := readSharedStrings(entries)
	if err != nil {
		return nil, err
	}
	sheets, err := worksheetPaths(entries)
	if err != nil {
		return nil, err
	}
	var rows []Row
	for _, sheet := range sheets {
		data, ok := entries[sheet.path]
		if !ok {
			return nil, fmt.Errorf("Excel 工作表「%s」缺少 %s", sheet.name, sheet.path)
		}
		sheetRows, err := readSheet(data, shared)
		if err != nil {
			return nil, fmt.Errorf("Excel 工作表「%s」解析失败: %w", sheet.name, err)
		}
		rows = append(rows, toRows(sheetRows, true)...)
	}
	return rows, nil
}

// checkPackage 逐条目解压（按实际字节数计量，声明的大小可以伪造），检查总量、压缩比与 XML 结构，返回 XML 条目的内容。
func checkPackage(archive *zip.Reader) (map[string][]byte, error) {
	entries := map[string][]byte{}
	var total int64
	for _, file := range archive.File {
		if strings.HasSuffix(file.Name, "/") {
			continue
		}
		reader, err := file.Open()
		if err != nil {
			return nil, fmt.Errorf("Excel 文件条目 %s 无法读取: %w", file.Name, err)
		}
		isXML := strings.HasSuffix(file.Name, ".xml") || strings.HasSuffix(file.Name, ".rels")
		var buf bytes.Buffer
		var sink io.Writer = io.Discard
		if isXML {
			sink = &buf
		}
		read, err := io.Copy(sink, io.LimitReader(reader, MaxUnzippedBytes-total+1))
		_ = reader.Close()
		if err != nil {
			return nil, fmt.Errorf("Excel 文件条目 %s 无法读取: %w", file.Name, err)
		}
		total += read
		if total > MaxUnzippedBytes {
			return nil, fmt.Errorf("Excel 文件解压后超过 %d 字节", MaxUnzippedBytes)
		}
		if read > zipGraceEntryBytes && read > int64(file.CompressedSize64)*zipMaxInflateRatio {
			return nil, fmt.Errorf("Excel 文件条目 %s 的压缩比超过 %d 倍", file.Name, zipMaxInflateRatio)
		}
		if isXML {
			if err := checkWellFormed(buf.Bytes()); err != nil {
				return nil, fmt.Errorf("Excel 文件条目 %s 不是合法的 XML: %w", file.Name, err)
			}
			entries[file.Name] = buf.Bytes()
		}
	}
	return entries, nil
}

func checkWellFormed(data []byte) error {
	decoder := xml.NewDecoder(bytes.NewReader(data))
	for {
		// Token（不是 RawToken）校验开始与结束标签匹配
		if _, err := decoder.Token(); err != nil {
			if errors.Is(err, io.EOF) {
				return nil
			}
			return err
		}
	}
}

// 只解析用到的元素与属性；命名空间按本地名匹配。
type xmlRelationships struct {
	Items []struct {
		ID     string `xml:"Id,attr"`
		Type   string `xml:"Type,attr"`
		Target string `xml:"Target,attr"`
	} `xml:"Relationship"`
}

type sheetRef struct{ name, path string }

// worksheetPaths 按 workbook.xml 的顺序列出工作表（关系类型为 worksheet，图表页等不读）。
func worksheetPaths(entries map[string][]byte) ([]sheetRef, error) {
	workbookPath := "xl/workbook.xml"
	if data, ok := entries["_rels/.rels"]; ok {
		var rels xmlRelationships
		if err := xml.Unmarshal(data, &rels); err != nil {
			return nil, err
		}
		for _, rel := range rels.Items {
			if strings.HasSuffix(rel.Type, "/officeDocument") {
				workbookPath = strings.TrimPrefix(rel.Target, "/")
			}
		}
	}
	data, ok := entries[workbookPath]
	if !ok {
		return nil, fmt.Errorf("Excel 文件缺少 %s", workbookPath)
	}
	var workbook struct {
		Sheets []struct {
			Name  string     `xml:"name,attr"`
			Attrs []xml.Attr `xml:",any,attr"`
		} `xml:"sheets>sheet"`
	}
	if err := xml.Unmarshal(data, &workbook); err != nil {
		return nil, err
	}
	dir := path.Dir(workbookPath)
	relsPath := path.Join(dir, "_rels", path.Base(workbookPath)+".rels")
	targets := map[string]string{}
	if data, ok := entries[relsPath]; ok {
		var rels xmlRelationships
		if err := xml.Unmarshal(data, &rels); err != nil {
			return nil, err
		}
		for _, rel := range rels.Items {
			if strings.HasSuffix(rel.Type, "/worksheet") {
				targets[rel.ID] = resolvePart(dir, rel.Target)
			}
		}
	}
	var sheets []sheetRef
	for _, sheet := range workbook.Sheets {
		for _, attr := range sheet.Attrs {
			if attr.Name.Local != "id" {
				continue
			}
			if target, ok := targets[attr.Value]; ok {
				sheets = append(sheets, sheetRef{name: sheet.Name, path: target})
			}
		}
	}
	return sheets, nil
}

func resolvePart(dir, target string) string {
	if strings.HasPrefix(target, "/") {
		return strings.TrimPrefix(target, "/")
	}
	return path.Clean(path.Join(dir, target))
}

// richText <si> 与 <is>：直接的 <t> 或各 <r> 的 <t> 拼接；注音 <rPh> 不计入。
type richText struct {
	T    *string `xml:"t"`
	Runs []struct {
		T string `xml:"t"`
	} `xml:"r"`
}

func (r richText) String() string {
	if r.T != nil && len(r.Runs) == 0 {
		return decodeEscapes(*r.T)
	}
	var b strings.Builder
	if r.T != nil {
		b.WriteString(*r.T)
	}
	for _, run := range r.Runs {
		b.WriteString(run.T)
	}
	return decodeEscapes(b.String())
}

func readSharedStrings(entries map[string][]byte) ([]string, error) {
	data, ok := entries["xl/sharedStrings.xml"]
	if !ok {
		return nil, nil
	}
	var sst struct {
		Items []richText `xml:"si"`
	}
	if err := xml.Unmarshal(data, &sst); err != nil {
		return nil, err
	}
	values := make([]string, len(sst.Items))
	for i, item := range sst.Items {
		values[i] = item.String()
	}
	return values, nil
}

// decodeEscapes 还原 OOXML 的 `_xHHHH_` 转义（POI XSSFRichTextString#utfDecode）。
func decodeEscapes(value string) string {
	if !strings.Contains(value, "_x") {
		return value
	}
	var b strings.Builder
	for i := 0; i < len(value); {
		if value[i] == '_' && isEscapeAt(value, i) {
			code, _ := strconv.ParseUint(value[i+2:i+6], 16, 16)
			b.WriteRune(rune(code))
			i += 7
			continue
		}
		b.WriteByte(value[i])
		i++
	}
	return b.String()
}

type xmlCell struct {
	Ref    string   `xml:"r,attr"`
	Type   string   `xml:"t,attr"`
	Value  *string  `xml:"v"`
	Inline richText `xml:"is"`
}

type xmlRow struct {
	Index string    `xml:"r,attr"`
	Cells []xmlCell `xml:"c"`
}

// readSheet 读出各行的单元格（按列下标放置），行按出现顺序。
func readSheet(data []byte, shared []string) ([][]cellValue, error) {
	var sheet struct {
		Rows []xmlRow `xml:"sheetData>row"`
	}
	if err := xml.Unmarshal(data, &sheet); err != nil {
		return nil, err
	}
	rows := make([][]cellValue, 0, len(sheet.Rows))
	for _, row := range sheet.Rows {
		var cells []cellValue
		next := 0
		for _, cell := range row.Cells {
			column := next
			if cell.Ref != "" {
				parsed, ok := columnIndex(cell.Ref)
				if !ok {
					return nil, fmt.Errorf("单元格引用 %q 不合法", cell.Ref)
				}
				column = parsed
			}
			next = column + 1
			value, err := cellOf(cell, shared)
			if err != nil {
				return nil, err
			}
			for len(cells) <= column {
				cells = append(cells, cellValue{})
			}
			cells[column] = autoTrim(value)
		}
		rows = append(rows, cells)
	}
	return rows, nil
}

func cellOf(cell xmlCell, shared []string) (cellValue, error) {
	switch cell.Type {
	case "s":
		if cell.Value == nil {
			return cellValue{}, nil
		}
		index, err := strconv.Atoi(strings.TrimSpace(*cell.Value))
		if err != nil || index < 0 || index >= len(shared) {
			return cellValue{}, fmt.Errorf("共享字符串编号 %q 不存在", *cell.Value)
		}
		return cellValue{kind: valueString, text: shared[index]}, nil
	case "inlineStr":
		return cellValue{kind: valueString, text: cell.Inline.String()}, nil
	case "str", "d":
		if cell.Value == nil {
			return cellValue{}, nil
		}
		return cellValue{kind: valueString, text: decodeEscapes(*cell.Value)}, nil
	case "b":
		if cell.Value == nil {
			return cellValue{}, nil
		}
		text := "false"
		if strings.TrimSpace(*cell.Value) == "1" {
			text = "true"
		}
		return cellValue{kind: valueBool, text: text}, nil
	case "e":
		// Fesod 将错误单元格的值保留在 String 字段，Long 字段转换失败。
		if cell.Value == nil {
			return cellValue{}, nil
		}
		return cellValue{kind: valueError, text: *cell.Value}, nil
	case "", "n":
		if cell.Value == nil || strings.TrimSpace(*cell.Value) == "" {
			return cellValue{}, nil
		}
		raw := strings.TrimSpace(*cell.Value)
		if _, ok := new(big.Float).SetString(raw); !ok {
			return cellValue{}, fmt.Errorf("数值 %q 不合法", raw)
		}
		return cellValue{kind: valueNumber, text: raw}, nil
	default:
		return cellValue{}, fmt.Errorf("单元格类型 %q 不支持", cell.Type)
	}
}

// columnIndex 单元格引用（如 AB12）的列下标，从 0 开始。
func columnIndex(ref string) (int, bool) {
	index := 0
	letters := 0
	for _, ch := range ref {
		upper := ch &^ 0x20
		if upper < 'A' || upper > 'Z' {
			break
		}
		index = index*26 + int(upper-'A'+1)
		letters++
		if index > 16384 {
			return 0, false
		}
	}
	if letters == 0 {
		return 0, false
	}
	return index - 1, true
}

// autoTrim Java String#trim 去掉首尾不大于空格的字符，去完为空按空单元格（ReadCellData#checkEmpty）。
func autoTrim(cell cellValue) cellValue {
	if cell.kind != valueString {
		return cell
	}
	trimmed := javaTrim(cell.text)
	if trimmed == "" {
		return cellValue{}
	}
	return cellValue{kind: valueString, text: trimmed}
}

// javaTrim Java String#trim。
func javaTrim(text string) string {
	return strings.TrimFunc(text, func(r rune) bool { return r <= ' ' })
}

// toRows 第一行为表头，其余为数据；skipBlank 为真时跳过空行。
func toRows(sheetRows [][]cellValue, skipBlank bool) []Row {
	if len(sheetRows) == 0 {
		return nil
	}
	columns := map[string]int{}
	for index, cell := range sheetRows[0] {
		var name string
		switch cell.kind {
		case valueString, valueBool, valueError:
			name = cell.text
		case valueNumber:
			name = plainNumber(cell.text)
		}
		if name == "" {
			continue
		}
		if _, exists := columns[name]; !exists {
			columns[name] = index
		}
	}
	var rows []Row
	for _, cells := range sheetRows[1:] {
		if skipBlank && isBlank(cells) {
			continue
		}
		rows = append(rows, Row{columns: columns, cells: cells})
	}
	return rows
}

func isBlank(cells []cellValue) bool {
	for _, cell := range cells {
		if cell.kind != valueEmpty {
			return false
		}
	}
	return true
}
