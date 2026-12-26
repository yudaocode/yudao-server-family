package web

import (
	"bytes"
	"io"
)

// partHeaderMeter 套在请求体上，边读边量每个部件头的原始字节数：从边界的下一行数到结尾空行（含），与 Tomcat
// MultipartStream#readHeaders 相同。标准库只给出解析后的头，冒号后的空白、折行已经丢失，不能用来折算。
//
// 边界的识别与 mime/multipart 一致（行首的 `--boundary` 后面是空白或换行；第一个边界只用 LF 换行时，后面的边界也按 LF
// 找），所以 sizes 与 NextRawPart 返回的部件按顺序一一对应，标准库返回部件时它的头已经读完。
type partHeaderMeter struct {
	source    io.Reader
	delimiter []byte
	step      func(*partHeaderMeter) bool
	pending   []byte // 读到、还没有处理的字节
	size      int    // 当前部件头已有的字节数
	line      int    // 当前行已有的字节数
	first     byte   // 当前行的第一个字节
	sizes     []int
}

func newPartHeaderMeter(source io.Reader, boundary string) *partHeaderMeter {
	// 开头补一个换行：请求体一开始就是边界时没有前面的 CRLF
	return &partHeaderMeter{source: source, delimiter: []byte("\r\n--" + boundary), step: (*partHeaderMeter).content, pending: []byte("\r\n")}
}

func (m *partHeaderMeter) Read(p []byte) (int, error) {
	n, err := m.source.Read(p)
	m.pending = append(m.pending, p[:n]...)
	for m.step(m) {
	}
	return n, err
}

// content 在前导或部件内容里找下一个边界。各步返回 false 表示要等更多数据。
func (m *partHeaderMeter) content() bool {
	index := bytes.Index(m.pending, m.delimiter)
	if index < 0 {
		m.discard(max(0, len(m.pending)-len(m.delimiter)+1))
		return false
	}
	end := index + len(m.delimiter)
	if end == len(m.pending) { // 还要看边界后面的一个字节
		m.discard(index)
		return false
	}
	m.discard(end)
	if bytes.IndexByte([]byte(" \t\r\n"), m.pending[0]) >= 0 {
		if len(m.sizes) == 0 && m.pending[0] == '\n' {
			m.delimiter = m.delimiter[1:]
		}
		m.step = (*partHeaderMeter).boundaryLine
	}
	return true
}

// boundaryLine 跳过边界所在行剩下的部分。
func (m *partHeaderMeter) boundaryLine() bool {
	index := bytes.IndexByte(m.pending, '\n')
	if index < 0 {
		m.discard(len(m.pending))
		return false
	}
	m.discard(index + 1)
	m.size, m.line, m.step = 0, 0, (*partHeaderMeter).header
	return true
}

// header 逐行计数，到空行为止。
func (m *partHeaderMeter) header() bool {
	if len(m.pending) == 0 {
		return false
	}
	if m.line == 0 {
		m.first = m.pending[0]
	}
	index := bytes.IndexByte(m.pending, '\n')
	count := index + 1
	if index < 0 {
		count = len(m.pending)
	}
	m.size += count
	m.line += count
	m.discard(count)
	if index < 0 {
		return false
	}
	if m.line == 1 || m.line == 2 && m.first == '\r' {
		m.sizes = append(m.sizes, m.size)
		m.pending = append([]byte("\r\n"), m.pending...) // 内容为空时，边界紧跟在空行后面
		m.step = (*partHeaderMeter).content
	}
	m.line = 0
	return true
}

func (m *partHeaderMeter) discard(count int) {
	m.pending = m.pending[:copy(m.pending, m.pending[count:])]
}
