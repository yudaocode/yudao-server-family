package filetype

// textStatistics 对应 Tika 的 TextStatistics：统计各字节出现次数，判断像不像 ASCII 或 UTF-8 文本。
type textStatistics struct {
	counts [256]int
	total  int
}

func (s *textStatistics) addData(buf []byte) {
	for _, b := range buf {
		s.counts[b]++
		s.total++
	}
}

func (s *textStatistics) count(from, to int) int {
	n := 0
	for i := from; i < to; i++ {
		n += s.counts[i]
	}
	return n
}

// countSafeControl 统计允许出现在文本里的控制字符：制表、换行、回车、换页、ESC。
func (s *textStatistics) countSafeControl() int {
	return s.counts['\t'] + s.counts['\n'] + s.counts['\r'] + s.counts[0x0c] + s.counts[0x1b]
}

// isMostlyAscii 对应 isMostlyAscii：不安全的控制字符少于 2%，可打印 ASCII 加安全控制字符超过 90%。
func (s *textStatistics) isMostlyAscii() bool {
	control := s.count(0, 0x20)
	ascii := s.count(0x20, 128)
	safe := s.countSafeControl()
	return s.total > 0 && (control-safe)*100 < s.total*2 && (ascii+safe)*100 > s.total*90
}

// looksLikeUTF8 对应 looksLikeUTF8：UTF-8 起始字节与续字节数量大致对应，且没有 0xF8 以上的字节。
func (s *textStatistics) looksLikeUTF8() bool {
	control := s.count(0, 0x20)
	utf8 := s.count(0x20, 0x80)
	safe := s.countSafeControl()
	expectedContinuation := 0
	leading := [3]int{s.count(0xc0, 0xe0), s.count(0xe0, 0xf0), s.count(0xf0, 0xf8)}
	for i, l := range leading {
		utf8 += l
		expectedContinuation += (i + 1) * l
	}
	continuation := s.count(0x80, 0xc0)
	return utf8 > 0 && continuation <= expectedContinuation && continuation >= expectedContinuation-3 &&
		s.count(0xf8, 0x100) == 0 && (control-safe)*100 < utf8*2
}

// detectText 对应 TextDetector.detect：没有任何 magic 命中时的兜底，只看开头 bytesToTest 个字节，
// 像文本返回 true（text/plain），否则 false（application/octet-stream）。
func detectText(data []byte, bytesToTest int) bool {
	if len(data) > bytesToTest {
		data = data[:bytesToTest]
	}
	var stats textStatistics
	stats.addData(data)
	return stats.isMostlyAscii() || stats.looksLikeUTF8()
}
