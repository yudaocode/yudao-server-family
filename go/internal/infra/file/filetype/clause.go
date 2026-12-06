package filetype

import (
	"strconv"
	"strings"
	"unicode/utf16"
)

// clause 对应 Tika 的 Clause：对文件头部字节求值的匹配条件。
type clause interface {
	eval(data []byte) bool
	size() int
	String() string
}

// magic 对应 Tika 的 Magic：某个类型的一条 magic 规则，带优先级。
type magic struct {
	typ      *mimeType
	priority int
	clause   clause
	str      string
}

func newMagic(t *mimeType, priority int, c clause) *magic {
	return &magic{typ: t, priority: priority, clause: c, str: "[" + strconv.Itoa(priority) + "/" + c.String() + "]"}
}

func (m *magic) eval(data []byte) bool { return m.clause.eval(data) }

func (m *magic) size() int { return m.clause.size() }

// compareMagic 对应 Magic.compareTo：优先级高的在前，其次长度大的在前，再按类型名、描述串倒序。
func compareMagic(a, o *magic) int {
	diff := o.priority - a.priority
	if diff == 0 {
		diff = o.size() - a.size()
	}
	if diff == 0 {
		diff = javaCompareStrings(o.typ.name(), a.typ.name())
	}
	if diff == 0 {
		diff = javaCompareStrings(o.str, a.str)
	}
	return diff
}

// javaCompareStrings 按 Java String.compareTo 的规则（UTF-16 码元字典序）比较。
func javaCompareStrings(a, b string) int {
	if isASCII(a) && isASCII(b) {
		return strings.Compare(a, b)
	}
	ua, ub := utf16.Encode([]rune(a)), utf16.Encode([]rune(b))
	for i := 0; i < len(ua) && i < len(ub); i++ {
		if ua[i] != ub[i] {
			return int(ua[i]) - int(ub[i])
		}
	}
	return len(ua) - len(ub)
}

func isASCII(s string) bool {
	for i := 0; i < len(s); i++ {
		if s[i] >= 0x80 {
			return false
		}
	}
	return true
}

// magicMatch 对应 Tika 的 MagicMatch：一条 `<match>`，由 MagicDetector 求值。
type magicMatch struct {
	mediaType *mediaType
	kind      string
	offset    *string
	value     *string
	mask      *string
	detector  *magicDetector
}

func nullable(s *string) string {
	if s == nil {
		return "null"
	}
	return *s
}

// eval 对应 MagicMatch.eval：detector 命中时返回的是这条 magic 自己的类型，Java 用 `!= MediaType.OCTET_STREAM`
// 判断是否命中，所以类型本身就是 application/octet-stream 的 magic（如 host16 0x1F1F）永远不会命中。
func (m *magicMatch) eval(data []byte) bool {
	return m.detector.matches(data) && !m.mediaType.equals(mediaTypeOctetStream)
}

func (m *magicMatch) size() int { return m.detector.getLength() }

func (m *magicMatch) String() string {
	return m.mediaType.String() + " " + m.kind + " " + nullable(m.offset) + " " + nullable(m.value) + " " + nullable(m.mask)
}

// andClause 对应 AndClause：全部满足。
type andClause struct{ clauses []clause }

func (c *andClause) eval(data []byte) bool {
	for _, sub := range c.clauses {
		if !sub.eval(data) {
			return false
		}
	}
	return true
}

func (c *andClause) size() int {
	size := 0
	for _, sub := range c.clauses {
		size += sub.size()
	}
	return size
}

func (c *andClause) String() string { return "and" + joinClauses(c.clauses) }

// orClause 对应 OrClause：任一满足。
type orClause struct{ clauses []clause }

func (c *orClause) eval(data []byte) bool {
	for _, sub := range c.clauses {
		if sub.eval(data) {
			return true
		}
	}
	return false
}

func (c *orClause) size() int {
	size := 0
	for _, sub := range c.clauses {
		if s := sub.size(); s > size {
			size = s
		}
	}
	return size
}

func (c *orClause) String() string { return "or" + joinClauses(c.clauses) }

// minShouldMatchClause 对应 MinShouldMatchClause：至少 min 条满足。
type minShouldMatchClause struct {
	min     int
	clauses []clause
}

func (c *minShouldMatchClause) eval(data []byte) bool {
	matches := 0
	for _, sub := range c.clauses {
		if sub.eval(data) {
			matches++
			if matches >= c.min {
				return true
			}
		}
	}
	return false
}

func (c *minShouldMatchClause) size() int {
	size := 0
	for _, sub := range c.clauses {
		if s := sub.size(); s > size {
			size = s
		}
	}
	return size
}

func (c *minShouldMatchClause) String() string {
	return "minShouldMatch (min: " + strconv.Itoa(c.min) + ") " + joinClauses(c.clauses)
}

// joinClauses 对应 Java List/Arrays 的 toString：`[a, b]`。
func joinClauses(cs []clause) string {
	parts := make([]string, len(cs))
	for i, c := range cs {
		parts[i] = c.String()
	}
	return "[" + strings.Join(parts, ", ") + "]"
}
