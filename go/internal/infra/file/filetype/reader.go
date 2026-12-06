package filetype

import (
	"bytes"
	"encoding/xml"
	"errors"
	"fmt"
	"io"
	"strconv"
	"strings"
)

var errBothRootXMLEmpty = errors.New("filetype: Both namespaceURI and localName cannot be empty")

// mimeTypesReader 对应 Tika 的 MimeTypesReader：把 tika-mimetypes.xml 读入 mimeTypes。
// Java 用非命名空间感知的 SAX 解析，按 qName 处理 mime-type、alias、sub-class-of、glob、root-XML、magic、match 等元素；
// 这里用 encoding/xml 按同样的顺序处理，嵌套的 `<match>` 用 clauseRecord 栈还原为 AndClause、OrClause、MinShouldMatchClause。
type mimeTypesReader struct {
	types    *mimeTypes
	typ      *mimeType
	priority int
	current  *clauseRecord
}

// minShouldMatchVal 对应 MimeTypesReader.MinShouldMatchVal：只在 stop 时换成真正的 MinShouldMatchClause。
type minShouldMatchVal struct{ val int }

func (m *minShouldMatchVal) eval([]byte) bool {
	panic("filetype: minShouldMatchVal 只是占位，不能求值")
}
func (m *minShouldMatchVal) size() int      { return 0 }
func (m *minShouldMatchVal) String() string { return "minShouldMatch " + strconv.Itoa(m.val) }

// clauseRecord 对应 MimeTypesReader.ClauseRecord。
type clauseRecord struct {
	parent     *clauseRecord
	clause     clause
	subclauses []clause
}

func (r *mimeTypesReader) newClauseRecord(c clause) *clauseRecord {
	return &clauseRecord{parent: r.current, clause: c}
}

// stop 对应 ClauseRecord.stop：有子条件的 match 与子条件组成 And；子条件有多个时先组成 Or。
func (r *mimeTypesReader) stop(rec *clauseRecord) error {
	if v, ok := rec.clause.(*minShouldMatchVal); ok {
		if len(rec.subclauses) == 0 {
			return errors.New("filetype: clauses must be not null with size > 0")
		}
		if v.val > len(rec.subclauses) {
			return fmt.Errorf("filetype: min (%d) cannot be > clauses.size (%d)", v.val, len(rec.subclauses))
		}
		if v.val <= 0 {
			return fmt.Errorf("filetype: min cannot be <= 0: %d", v.val)
		}
		rec.clause = &minShouldMatchClause{min: v.val, clauses: rec.subclauses}
	} else if rec.subclauses != nil {
		var sub clause
		if len(rec.subclauses) == 1 {
			sub = rec.subclauses[0]
		} else {
			sub = &orClause{clauses: rec.subclauses}
		}
		rec.clause = &andClause{clauses: []clause{rec.clause, sub}}
	}
	if rec.parent == nil {
		return errors.New("filetype: match 不在 magic 内")
	}
	rec.parent.subclauses = append(rec.parent.subclauses, rec.clause)
	r.current = rec.parent
	return nil
}

func attrValue(attrs []xml.Attr, name string) *string {
	for i := range attrs {
		if attrs[i].Name.Space == "" && attrs[i].Name.Local == name {
			v := attrs[i].Value
			return &v
		}
	}
	return nil
}

func qName(n xml.Name) string {
	if n.Space == "" {
		return n.Local
	}
	return n.Space + ":" + n.Local
}

// read 读取一份 mimetypes XML。
func (r *mimeTypesReader) read(data []byte) error {
	dec := xml.NewDecoder(bytes.NewReader(data))
	dec.Strict = true
	for {
		tok, err := dec.Token()
		if err == io.EOF {
			return nil
		}
		if err != nil {
			return err
		}
		switch t := tok.(type) {
		case xml.StartElement:
			if err := r.startElement(qName(t.Name), t.Attr); err != nil {
				return err
			}
		case xml.EndElement:
			if err := r.endElement(qName(t.Name)); err != nil {
				return err
			}
		}
	}
}

func (r *mimeTypesReader) startElement(name string, attrs []xml.Attr) error {
	if r.typ == nil {
		if name == "mime-type" {
			typeName := attrValue(attrs, "type")
			interpreted := false
			if v := attrValue(attrs, "interpreted"); v != nil && *v == "true" {
				interpreted = true
			}
			if typeName == nil {
				return errors.New("filetype: mime-type 缺少 type 属性")
			}
			t, err := r.types.forNameRegister(*typeName)
			if err != nil {
				return err
			}
			r.typ = t
			t.interpreted = interpreted
		}
		return nil
	}
	switch name {
	case "alias":
		v := attrValue(attrs, "type")
		if v == nil {
			return errors.New("filetype: alias 缺少 type 属性")
		}
		alias := parseMediaType(*v)
		if alias == nil {
			return errors.New("filetype: alias 非法: " + *v)
		}
		r.types.registry.addAlias(r.typ.typ, alias)
	case "sub-class-of":
		v := attrValue(attrs, "type")
		if v == nil {
			return errors.New("filetype: sub-class-of 缺少 type 属性")
		}
		parent := parseMediaType(*v)
		if parent == nil {
			return errors.New("filetype: sub-class-of 非法: " + *v)
		}
		r.types.registry.addSuperType(r.typ.typ, parent)
	case "glob":
		if pattern := attrValue(attrs, "pattern"); pattern != nil {
			isRegex := false
			if v := attrValue(attrs, "isregex"); v != nil {
				isRegex = strings.EqualFold(*v, "true")
			}
			if err := r.types.patterns.add(*pattern, isRegex, r.typ); err != nil {
				return err
			}
		}
	case "root-XML":
		var ns, local string
		if v := attrValue(attrs, "namespaceURI"); v != nil {
			ns = *v
		}
		if v := attrValue(attrs, "localName"); v != nil {
			local = *v
		}
		return r.typ.addRootXML(ns, local)
	case "match":
		if v := attrValue(attrs, "minShouldMatch"); v != nil {
			n, err := strconv.ParseInt(*v, 10, 32)
			if err != nil {
				return err
			}
			r.current = r.newClauseRecord(&minShouldMatchVal{val: int(n)})
			return nil
		}
		kind := attrValue(attrs, "type")
		k := "string"
		if kind != nil {
			k = *kind
		}
		offset, value, mask := attrValue(attrs, "offset"), attrValue(attrs, "value"), attrValue(attrs, "mask")
		det, err := parseMagicDetector(r.typ.typ, k, offset, value, mask)
		if err != nil {
			return err
		}
		r.current = r.newClauseRecord(&magicMatch{
			mediaType: r.typ.typ, kind: k, offset: offset, value: value, mask: mask, detector: det,
		})
	case "magic":
		r.priority = 50
		if v := attrValue(attrs, "priority"); v != nil && len(*v) > 0 {
			n, err := strconv.ParseInt(*v, 10, 32)
			if err != nil {
				return err
			}
			r.priority = int(n)
		}
		r.current = r.newClauseRecord(nil)
	}
	return nil
}

func (r *mimeTypesReader) endElement(name string) error {
	if r.typ == nil {
		return nil
	}
	switch name {
	case "mime-type":
		r.typ = nil
	case "match":
		return r.stop(r.current)
	case "magic":
		for _, c := range r.current.subclauses {
			r.typ.addMagic(newMagic(r.typ, r.priority, c))
		}
		r.current = nil
	}
	return nil
}
