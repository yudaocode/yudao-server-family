package filetype

import (
	_ "embed"
	"sort"
	"strings"
	"sync"
	"unicode/utf16"
)

// tikaMimeTypesXML 是 tika-core 3.3.1 jar 里的 org/apache/tika/mime/tika-mimetypes.xml 原文，见同目录 NOTICE。
//
//go:embed tika-mimetypes.xml
var tikaMimeTypesXML []byte

// magicHeaderLength 对应 MimeTypes.getMinLength()：magic 与 XML 根元素只看文件头部 64KB。
const magicHeaderLength = 64 * 1024

// mimeTypes 对应 Tika 的 MimeTypes（在只有 tika-core、没有额外 Detector 服务时，DefaultDetector 等价于它）。
type mimeTypes struct {
	rootMimeType *mimeType
	textMimeType *mimeType
	htmlMimeType *mimeType
	xmlMimeType  *mimeType
	registry     *mediaTypeRegistry
	types        map[string]*mimeType
	patterns     *patterns
	magics       []*magic
	xmls         []*mimeType
}

var (
	defaultMimeTypesOnce sync.Once
	defaultMimeTypes     *mimeTypes
	defaultMimeTypesErr  error
)

// getDefaultMimeTypes 对应 MimeTypes.getDefaultMimeTypes()：首次调用时解析内嵌的 tika-mimetypes.xml。
func getDefaultMimeTypes() (*mimeTypes, error) {
	defaultMimeTypesOnce.Do(func() {
		defaultMimeTypes, defaultMimeTypesErr = loadMimeTypes(tikaMimeTypesXML)
	})
	return defaultMimeTypes, defaultMimeTypesErr
}

func newMimeTypes() *mimeTypes {
	m := &mimeTypes{
		registry: newMediaTypeRegistry(),
		types:    map[string]*mimeType{},
	}
	m.patterns = newPatterns(m.registry)
	m.rootMimeType = newMimeType(mediaTypeOctetStream)
	m.textMimeType = newMimeType(mediaTypeTextPlain)
	m.htmlMimeType = newMimeType(mediaTypeTextHTML)
	m.xmlMimeType = newMimeType(mediaTypeApplicationXML)
	m.add(m.rootMimeType)
	m.add(m.textMimeType)
	m.add(m.xmlMimeType)
	return m
}

// loadMimeTypes 对应 MimeTypesFactory.create：读取 XML 后调用 init 固定 magic 与 root-XML 的顺序。
func loadMimeTypes(xmlData []byte) (*mimeTypes, error) {
	m := newMimeTypes()
	r := &mimeTypesReader{types: m}
	if err := r.read(xmlData); err != nil {
		return nil, err
	}
	m.init()
	return m, nil
}

func (m *mimeTypes) add(t *mimeType) {
	m.registry.addType(t.typ)
	m.types[t.typ.String()] = t
}

// forNameRegister 对应 MimeTypes.forName：按规范化后的名字查找，没有则新建并登记。仅用于载入 XML。
func (m *mimeTypes) forNameRegister(name string) (*mimeType, error) {
	t := parseMediaType(name)
	if t == nil {
		return nil, &mimeTypeError{"Invalid media type name: " + name}
	}
	normalised := m.registry.normalize(t)
	if mime, ok := m.types[normalised.String()]; ok {
		return mime, nil
	}
	mime := newMimeType(t)
	m.add(mime)
	return mime, nil
}

// forName 对应 MimeTypes.forName 的查询语义，但不登记新类型（Java 会把未知类型登记进全局表，
// Go 里 forName 是并发读，登记只会让表无限增长，且不影响任何识别结果）。
func (m *mimeTypes) forName(name string) (*mimeType, error) {
	t := parseMediaType(name)
	if t == nil {
		return nil, &mimeTypeError{"Invalid media type name: " + name}
	}
	if mime, ok := m.types[m.registry.normalize(t).String()]; ok {
		return mime, nil
	}
	return newMimeType(t), nil
}

// mimeTypeError 对应 MimeTypeException。
type mimeTypeError struct{ msg string }

func (e *mimeTypeError) Error() string { return "filetype: " + e.msg }

// init 对应 MimeTypes.init：汇总所有类型的 magic 与 root-XML，并排序。
func (m *mimeTypes) init() {
	names := make([]string, 0, len(m.types))
	for n := range m.types {
		names = append(names, n)
	}
	sort.Strings(names)
	m.magics = m.magics[:0]
	m.xmls = m.xmls[:0]
	for _, n := range names {
		t := m.types[n]
		m.magics = append(m.magics, t.magics...)
		if t.rootXML != nil {
			m.xmls = append(m.xmls, t)
		}
	}
	sort.SliceStable(m.magics, func(i, j int) bool { return compareMagic(m.magics[i], m.magics[j]) < 0 })
	sort.SliceStable(m.xmls, func(i, j int) bool {
		return javaCompareStrings(m.xmls[i].name(), m.xmls[j].name()) < 0
	})
	m.patterns.finish()
}

// getMimeTypeByName 对应 MimeTypes.getMimeType(String)：先按原名，再按小写名，都不匹配则为 octet-stream。
func (m *mimeTypes) getMimeTypeByName(name string) *mimeType {
	if t := m.patterns.matches(name); t != nil {
		return t
	}
	if t := m.patterns.matches(javaToLowerEnglish(name)); t != nil {
		return t
	}
	return m.rootMimeType
}

// javaToLowerEnglish 近似 String.toLowerCase(Locale.ENGLISH)：Go 的逐字符小写与 Java 的差别只在 U+0130
// （Java 展开成 i 加组合点）和词尾的希腊 sigma，后者不会出现在任何已知扩展名里。
func javaToLowerEnglish(s string) string {
	s = strings.ReplaceAll(s, "\u0130", "i\u0307")
	return strings.ToLower(s)
}

// getMimeTypes 对应 MimeTypes.getMimeType(byte[])：按 magic 优先级匹配，XML 与 HTML 再按根元素细分，
// 没有任何 magic 命中时按文本统计兜底。data 最多 64KB。
func (m *mimeTypes) getMimeTypes(data []byte) []*mimeType {
	if len(data) == 0 {
		return []*mimeType{m.rootMimeType}
	}
	var result []*mimeType
	currentPriority := -1
	for _, mg := range m.magics {
		if currentPriority > 0 && currentPriority > mg.priority {
			break
		}
		if mg.eval(data) {
			result = append(result, mg.typ)
			currentPriority = mg.priority
		}
	}
	if len(result) > 0 {
		for i, matched := range result {
			name := matched.name()
			if name != "application/xml" && name != "text/html" {
				continue
			}
			if root, ok := extractRootElement(data); ok {
				for _, t := range m.xmls {
					if t.matchesXML(root.ns, root.local) {
						result[i] = t
						break
					}
				}
			} else if name == "application/xml" {
				// XML 的 magic 优先级高于 HTML：走到这里可能是不合法 XML 的 HTML（TIKA-2419），先单独试 HTML 的 magic，
				// 否则判为格式不正确的 XML，降为 text/plain
				isHTML := false
				for _, mg := range m.magics {
					if !mg.typ.typ.equals(m.htmlMimeType.typ) {
						continue
					}
					if mg.eval(data) {
						isHTML = true
						break
					}
				}
				if isHTML {
					result[i] = m.htmlMimeType
				} else {
					result[i] = m.textMimeType
				}
			}
		}
		return result
	}
	if detectText(data, magicHeaderLength) {
		return []*mimeType{m.textMimeType}
	}
	return []*mimeType{m.rootMimeType}
}

// applyHint 对应 MimeTypes.applyHint：线索类型与某个候选相同或是其子类型时，用线索替换；否则保持候选。
func (m *mimeTypes) applyHint(possible []*mimeType, hint *mimeType) []*mimeType {
	if len(possible) == 0 {
		return []*mimeType{hint}
	}
	for _, t := range possible {
		if hint.typ.equals(t.typ) || m.registry.isSpecializationOf(hint.typ, t.typ) {
			return []*mimeType{hint}
		}
	}
	return possible
}

// detect 对应 Tika.detect(byte[], name) 经 CompositeDetector 到 MimeTypes.detect 的全过程：
// 读取头部 64KB 做 magic 匹配，再把文件名当线索细分。resourceName 为 nil 表示不带文件名。
func (m *mimeTypes) detect(data []byte, resourceName *string) *mediaType {
	if len(data) > magicHeaderLength {
		data = data[:magicHeaderLength]
	}
	possible := m.getMimeTypes(data)

	if resourceName != nil {
		name, isHTTP, hasName := resourceNameForHint(*resourceName)
		if hasName {
			hint := m.getMimeTypeByName(name)
			// 服务端脚本（php、jsp 等）的扩展名在 http(s) 地址里不可信
			if !(isHTTP && hint.interpreted) {
				possible = m.applyHint(possible, hint)
			}
		}
	}

	var detected *mediaType
	if len(possible) == 0 {
		detected = mediaTypeOctetStream
	} else {
		detected = possible[0].typ
	}
	// CompositeDetector：只有比 octet-stream 更具体的结果才采用
	if m.registry.isSpecializationOf(detected, mediaTypeOctetStream) {
		return detected
	}
	return mediaTypeOctetStream
}

// resourceNameForHint 对应 MimeTypes.detect 里从 resourceName 取文件名的步骤：
// 先当 URI 解析，取解码后 path 的最后一段；不合法的 URI 直接用原字符串。
func resourceNameForHint(resourceName string) (name string, isHTTP, ok bool) {
	res, valid := parseURI(resourceName)
	if !valid {
		return resourceName, false, true
	}
	isHTTP = res.hasScheme && strings.HasPrefix(res.scheme, "http")
	if !res.hasPath {
		return "", isHTTP, false
	}
	u := utf16.Encode([]rune(res.path))
	slash := -1
	for i := len(u) - 1; i >= 0; i-- {
		if u[i] == '/' {
			slash = i
			break
		}
	}
	if slash+1 < len(u) {
		return string(utf16.Decode(u[slash+1:])), isHTTP, true
	}
	return "", isHTTP, false
}
