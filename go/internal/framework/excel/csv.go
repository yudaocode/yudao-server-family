package excel

import (
	"bytes"
	"fmt"
	"strings"
	"unicode/utf8"

	"yudao-server-family/go/internal/framework/web"
)

// readCSV Fesod 读取 CSV：按 UTF-8 解码（Java 取 JVM 默认字符集），开头的 BOM 跳过，第一条记录为表头。单元格都是文本，
// 全是空白时为空单元格，否则按 String#trim 去首尾空白。与工作表不同，全是空单元格的行（如 `,,`）也算一行数据。
func readCSV(content []byte) ([]Row, error) {
	records, err := parseCSV(web.JavaUTF8(bytes.TrimPrefix(content, []byte("\xEF\xBB\xBF"))))
	if err != nil {
		return nil, err
	}
	rows := make([][]cellValue, len(records))
	for i, record := range records {
		rows[i] = make([]cellValue, len(record))
		for j, value := range record {
			if strings.ContainsFunc(value, func(r rune) bool { return !web.JavaWhitespace(r) }) {
				rows[i][j] = cellValue{kind: valueString, text: javaTrim(value)}
			}
		}
	}
	return toRows(rows, false), nil
}

// parseCSV commons-csv 1.14.1 的 CSVFormat.DEFAULT：逗号分隔，CR、LF、CRLF 都是换行，空行不算记录；字段以双引号开头时到
// 配对的双引号结束，`""` 表示一个双引号，其间可以有逗号和换行，之后只能是空白。双引号没有配对时丢弃这条记录、正常结束
// （Fesod CsvExcelReadExecutor）。标准库 encoding/csv 对引号与 CR 的规则不同，不能代替。
func parseCSV(text string) ([][]string, error) {
	var records [][]string
	for {
		text = strings.TrimLeft(text, "\r\n")
		if text == "" {
			return records, nil
		}
		var record []string
		for {
			var value string
			if strings.HasPrefix(text, `"`) {
				var closed bool
				if value, text, closed = quotedField(text[1:]); !closed {
					return records, nil
				}
				if text != "" && !strings.ContainsRune(",\r\n", rune(text[0])) {
					return nil, fmt.Errorf("CSV 第 %d 条记录的双引号之后有多余字符", len(records)+1)
				}
			} else {
				end := strings.IndexAny(text, ",\r\n")
				if end < 0 {
					end = len(text)
				}
				value, text = text[:end], text[end:]
			}
			record = append(record, value)
			if !strings.HasPrefix(text, ",") {
				break
			}
			text = text[1:]
		}
		records = append(records, record)
	}
}

// quotedField 从开头的双引号之后读起，返回字段值，以及结束的双引号与其后空白（不含换行）之后的剩余文本。
func quotedField(text string) (value, rest string, closed bool) {
	var b strings.Builder
	for {
		end := strings.IndexByte(text, '"')
		if end < 0 {
			return "", "", false
		}
		b.WriteString(text[:end])
		text = text[end+1:]
		if !strings.HasPrefix(text, `"`) {
			break
		}
		b.WriteByte('"')
		text = text[1:]
	}
	for text != "" && text[0] != '\r' && text[0] != '\n' {
		r, size := utf8.DecodeRuneInString(text)
		if !web.JavaWhitespace(r) {
			break
		}
		text = text[size:]
	}
	return b.String(), text, true
}
