package filetype

import (
	"errors"
	"math"
	"regexp"
	"sort"
	"strings"
	"unicode/utf16"
)

// patterns 对应 Tika 的 Patterns：按文件名识别类型。匹配顺序是整名精确匹配、`*.ext` 扩展名（最长优先）、
// 复杂 glob/正则（按长度降序）。
type patterns struct {
	registry   *mediaTypeRegistry
	names      map[string]*mimeType
	extensions map[string]*mimeType
	globs      map[string]*globEntry
	// sortedGlobs 对应 Java 的 TreeMap<String, MimeType>(LengthComparator)，在载入结束后排序一次。
	sortedGlobs []*globEntry
	minExtLen   int
	maxExtLen   int
}

// globEntry 是一条复杂 glob：key 是 Java 正则文本（用于排序与冲突判断），re 是它的 Go 等价物。
type globEntry struct {
	key string
	re  *regexp.Regexp
	typ *mimeType
}

func newPatterns(registry *mediaTypeRegistry) *patterns {
	return &patterns{
		registry:   registry,
		names:      map[string]*mimeType{},
		extensions: map[string]*mimeType{},
		globs:      map[string]*globEntry{},
		minExtLen:  math.MaxInt32,
	}
}

// add 对应 Patterns.add：isJavaRegex 为真时按正则登记；否则无通配符的是文件名，形如 `*.ext` 的是扩展名，
// 其它通配符先编译成正则。同名冲突时更具体（子类型）的覆盖父类型，无法判断时报错。
func (p *patterns) add(pattern string, isJavaRegex bool, t *mimeType) error {
	if isJavaRegex {
		return p.addGlob(pattern, t)
	}
	if !strings.ContainsAny(pattern, "*?[") {
		return p.addName(pattern, t)
	}
	if strings.HasPrefix(pattern, "*") && !strings.ContainsAny(pattern[1:], "*?[") {
		ext := pattern[1:]
		if err := p.addExtension(ext, t); err != nil {
			return err
		}
		t.addExtension(ext)
		return nil
	}
	return p.addGlob(compileGlob(pattern), t)
}

func (p *patterns) replaceable(previous, t *mimeType) (replace, ignore bool) {
	if previous == nil || p.registry.isSpecializationOf(previous.typ, t.typ) {
		return true, false
	}
	if previous == t || p.registry.isSpecializationOf(t.typ, previous.typ) {
		return false, true
	}
	return false, false
}

func (p *patterns) addName(name string, t *mimeType) error {
	replace, ignore := p.replaceable(p.names[name], t)
	switch {
	case replace:
		p.names[name] = t
	case !ignore:
		return errors.New("filetype: Conflicting name pattern: " + name)
	}
	return nil
}

func (p *patterns) addExtension(ext string, t *mimeType) error {
	replace, ignore := p.replaceable(p.extensions[ext], t)
	switch {
	case replace:
		p.extensions[ext] = t
		n := javaLength(ext)
		if n < p.minExtLen {
			p.minExtLen = n
		}
		if n > p.maxExtLen {
			p.maxExtLen = n
		}
	case !ignore:
		return errors.New("filetype: Conflicting extension pattern: " + ext)
	}
	return nil
}

func (p *patterns) addGlob(glob string, t *mimeType) error {
	var previous *mimeType
	if e := p.globs[glob]; e != nil {
		previous = e.typ
	}
	replace, ignore := p.replaceable(previous, t)
	switch {
	case replace:
		if e := p.globs[glob]; e != nil {
			e.typ = t
			break
		}
		re, err := compileJavaRegex(glob, true)
		if err != nil {
			return err
		}
		p.globs[glob] = &globEntry{key: glob, re: re, typ: t}
	case !ignore:
		return errors.New("filetype: Conflicting glob pattern: " + glob)
	}
	return nil
}

// finish 在全部登记完成后固定 glob 的匹配顺序：键更长的在前，等长按字典序。
func (p *patterns) finish() {
	p.sortedGlobs = p.sortedGlobs[:0]
	for _, e := range p.globs {
		p.sortedGlobs = append(p.sortedGlobs, e)
	}
	sort.Slice(p.sortedGlobs, func(i, j int) bool {
		a, b := p.sortedGlobs[i].key, p.sortedGlobs[j].key
		if d := javaLength(b) - javaLength(a); d != 0 {
			return d < 0
		}
		return javaCompareStrings(a, b) < 0
	})
}

// matches 对应 Patterns.matches：没有匹配返回 nil。
func (p *patterns) matches(name string) *mimeType {
	if t, ok := p.names[name]; ok {
		return t
	}
	u := utf16.Encode([]rune(name))
	maxLen := p.maxExtLen
	if len(u) < maxLen {
		maxLen = len(u)
	}
	for n := maxLen; n >= p.minExtLen; n-- {
		if t, ok := p.extensions[string(utf16.Decode(u[len(u)-n:]))]; ok {
			return t
		}
	}
	for _, e := range p.sortedGlobs {
		if e.re.MatchString(name) {
			return e.typ
		}
	}
	return nil
}

// compileGlob 对应 Patterns.compile：通配符转 Java 正则，`?` 是任意单字符，`*` 是任意串，
// 正则元字符转义，首尾加 \A \z。
func compileGlob(glob string) string {
	var b strings.Builder
	b.WriteString(`\A`)
	for _, ch := range glob {
		switch {
		case ch == '?':
			b.WriteByte('.')
		case ch == '*':
			b.WriteString(".*")
		case strings.ContainsRune(`\[]^.-$+(){}|`, ch):
			b.WriteByte('\\')
			b.WriteRune(ch)
		default:
			b.WriteRune(ch)
		}
	}
	b.WriteString(`\z`)
	return b.String()
}

// javaLength 返回字符串按 UTF-16 码元计的长度（Java String.length）。
func javaLength(s string) int {
	n := 0
	for _, r := range s {
		if r >= 0x10000 {
			n += 2
		} else {
			n++
		}
	}
	return n
}
