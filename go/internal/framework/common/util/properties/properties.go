// Package properties JDK 17 java.util.Properties 的 load(Reader) 与遍历顺序。
//
// Spring Data Redis 把 INFO 的文本按 Properties#load 解析（Converters#toProperties），Jackson 序列化 Properties 与
// RedisConvert 的 forEach 都按底层 ConcurrentHashMap(8) 的遍历顺序。本包移植 Properties.LineReader、loadConvert 与
// load0，再按单线程 put 模拟 ConcurrentHashMap 的建表、扩容（transfer 的 lastRun 拆分）、树化（treeifyBin、
// tryPresize）与 TreeBin 的插入，得到同样的遍历顺序。对照由 testdata 下的 Java 探针结果保证（output/go/redis-monitor-probe）。
//
// 文本按 UTF-16 码元处理（与 Java char 一致）；输入里的非法 UTF-8 按 Go 的规则逐字节替换为 U+FFFD，
// Java 解码器对截断的多字节序列可能只替换一次（Redis INFO 是 ASCII，不涉及）。
package properties

import (
	"errors"
	"unicode/utf16"
)

// Entry 一个键值对。
type Entry struct {
	Key   string
	Value string
}

// ErrMalformedUnicode \uXXXX 不完整或含非十六进制字符（IllegalArgumentException("Malformed \\uxxxx encoding.")）。
var ErrMalformedUnicode = errors.New(`Malformed \uxxxx encoding.`)

// Load 按 Properties#load 解析 text，返回按 Properties 遍历顺序排列的键值（同一个键后写的值覆盖、位置不变）。
func Load(text string) ([]Entry, error) {
	reader := lineReader{in: utf16.Encode([]rune(text))}
	table := newTable(8)
	for {
		line, ok := reader.readLine()
		if !ok {
			break
		}
		key, value, err := splitLine(line)
		if err != nil {
			return nil, err
		}
		table.put(key, value)
	}
	return table.entries(), nil
}

// lineReader Properties.LineReader：读出一个逻辑行（跳过注释与空行、合并续行、去掉行首空白）。
type lineReader struct {
	in  []uint16
	off int
}

// readLine ok 为 false 对应 Java 返回 -1。
func (r *lineReader) readLine() (line []uint16, ok bool) {
	var buf []uint16
	skipWhiteSpace, appendedLineBegin, precedingBackslash := true, false, false
	for {
		if r.off >= len(r.in) {
			if len(buf) == 0 {
				return nil, false
			}
			if precedingBackslash {
				buf = buf[:len(buf)-1]
			}
			return buf, true
		}
		c := r.in[r.off]
		r.off++
		if skipWhiteSpace {
			if c == ' ' || c == '\t' || c == '\f' {
				continue
			}
			if !appendedLineBegin && (c == '\r' || c == '\n') {
				continue
			}
			skipWhiteSpace, appendedLineBegin = false, false
		}
		if len(buf) == 0 && (c == '#' || c == '!') {
			// 注释读到行尾；文件在注释里结束时返回 -1
			for {
				if r.off >= len(r.in) {
					return nil, false
				}
				c = r.in[r.off]
				r.off++
				if c == '\r' || c == '\n' {
					break
				}
			}
			skipWhiteSpace = true
			continue
		}
		if c != '\n' && c != '\r' {
			buf = append(buf, c)
			precedingBackslash = c == '\\' && !precedingBackslash
			continue
		}
		if len(buf) == 0 {
			skipWhiteSpace = true
			continue
		}
		if r.off >= len(r.in) {
			if precedingBackslash {
				buf = buf[:len(buf)-1]
			}
			return buf, true
		}
		if !precedingBackslash {
			return buf, true
		}
		// 续行：去掉行尾的反斜杠，跳过下一行的行首空白；\r\n 当作一个换行
		buf = buf[:len(buf)-1]
		skipWhiteSpace, appendedLineBegin, precedingBackslash = true, true, false
		if c == '\r' && r.in[r.off] == '\n' {
			r.off++
		}
	}
}

// splitLine Properties#load0：键在第一个未转义的 `=`、`:` 或空白处结束；值跳过分隔符两侧的空白（最多再吃一个
// `=` 或 `:`）。
func splitLine(line []uint16) (key, value []uint16, err error) {
	limit := len(line)
	keyLen, valueStart := 0, limit
	hasSep, precedingBackslash := false, false
	for keyLen < limit {
		c := line[keyLen]
		if (c == '=' || c == ':') && !precedingBackslash {
			valueStart, hasSep = keyLen+1, true
			break
		} else if (c == ' ' || c == '\t' || c == '\f') && !precedingBackslash {
			valueStart = keyLen + 1
			break
		}
		precedingBackslash = c == '\\' && !precedingBackslash
		keyLen++
	}
	for valueStart < limit {
		c := line[valueStart]
		if c != ' ' && c != '\t' && c != '\f' {
			if !hasSep && (c == '=' || c == ':') {
				hasSep = true
			} else {
				break
			}
		}
		valueStart++
	}
	if key, err = loadConvert(line, 0, keyLen); err != nil {
		return nil, nil, err
	}
	if value, err = loadConvert(line, valueStart, limit-valueStart); err != nil {
		return nil, nil, err
	}
	return key, value, nil
}

// loadConvert Properties#loadConvert：处理 \uXXXX、\t、\r、\n、\f，其它 `\x` 得到 x。
func loadConvert(in []uint16, off, length int) ([]uint16, error) {
	end := off + length
	out := make([]uint16, 0, length)
	for off < end {
		c := in[off]
		off++
		if c != '\\' {
			out = append(out, c)
			continue
		}
		// 反斜杠不会是区间的最后一个字符（readLine 去掉了行尾的单个反斜杠，键在未转义的分隔符处结束）
		c = in[off]
		off++
		if c == 'u' {
			if off > end-4 {
				return nil, ErrMalformedUnicode
			}
			value := uint16(0)
			for i := 0; i < 4; i++ {
				c = in[off]
				off++
				switch {
				case c >= '0' && c <= '9':
					value = value<<4 + c - '0'
				case c >= 'a' && c <= 'f':
					value = value<<4 + 10 + c - 'a'
				case c >= 'A' && c <= 'F':
					value = value<<4 + 10 + c - 'A'
				default:
					return nil, ErrMalformedUnicode
				}
			}
			out = append(out, value)
			continue
		}
		switch c {
		case 't':
			c = '\t'
		case 'r':
			c = '\r'
		case 'n':
			c = '\n'
		case 'f':
			c = '\f'
		}
		out = append(out, c)
	}
	return out, nil
}
