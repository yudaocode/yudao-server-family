package filetype

import "strings"

// mediaTypeRegistry 对应 Tika 的 MediaTypeRegistry：记录别名与「子类 -> 父类」继承关系。
// 键都是规范化后的类型字符串（含参数），与 Java 里以 MediaType 做键等价。
type mediaTypeRegistry struct {
	registry    map[string]*mediaType
	inheritance map[string]*mediaType
}

func newMediaTypeRegistry() *mediaTypeRegistry {
	return &mediaTypeRegistry{registry: map[string]*mediaType{}, inheritance: map[string]*mediaType{}}
}

func (r *mediaTypeRegistry) addType(t *mediaType) { r.registry[t.str] = t }

// addAlias 把 alias 登记为 t 的别名。
func (r *mediaTypeRegistry) addAlias(t, alias *mediaType) { r.registry[alias.str] = t }

func (r *mediaTypeRegistry) addSuperType(t, supertype *mediaType) { r.inheritance[t.str] = supertype }

// normalize 把别名换成规范类型，保留参数。
func (r *mediaTypeRegistry) normalize(t *mediaType) *mediaType {
	if t == nil {
		return nil
	}
	canonical := r.registry[t.baseType().str]
	if canonical == nil {
		return t
	}
	if t.hasParameters() {
		return newMediaTypeWithParams(canonical, t.params)
	}
	return canonical
}

// maxSuperTypeDepth 防御继承环：Java 遇到环会栈溢出，这里按不是特化关系处理。
const maxSuperTypeDepth = 256

// isSpecializationOf 对应 isSpecializationOf(a, b)：a 是 b 的真子类型。
func (r *mediaTypeRegistry) isSpecializationOf(a, b *mediaType) bool {
	return r.isInstanceOfDepth(r.getSupertype(a), b, 0)
}

func (r *mediaTypeRegistry) isInstanceOfDepth(a, b *mediaType, depth int) bool {
	if a == nil || depth > maxSuperTypeDepth {
		return false
	}
	return a.equals(b) || r.isInstanceOfDepth(r.getSupertype(a), b, depth+1)
}

// getSupertype 对应 getSupertype：先查显式继承，再按参数、+xml、+zip、text/*、*empty* 的隐式规则，
// 最后都归到 application/octet-stream。
func (r *mediaTypeRegistry) getSupertype(t *mediaType) *mediaType {
	if t == nil {
		return nil
	}
	if sup, ok := r.inheritance[t.str]; ok {
		return sup
	}
	switch {
	case t.hasParameters():
		return t.baseType()
	case strings.HasSuffix(t.subtype(), "+xml"):
		return mediaTypeApplicationXML
	case strings.HasSuffix(t.subtype(), "+zip"):
		return mediaTypeApplicationZip
	case t.typeName() == "text" && !mediaTypeTextPlain.equals(t):
		return mediaTypeTextPlain
	case strings.Contains(t.typeName(), "empty") && !mediaTypeEmpty.equals(t):
		return mediaTypeEmpty
	case !mediaTypeOctetStream.equals(t):
		return mediaTypeOctetStream
	}
	return nil
}
