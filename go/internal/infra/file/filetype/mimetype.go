package filetype

// mimeType 对应 Tika 的 MimeType：一个媒体类型及其 magic、root-XML、扩展名。
type mimeType struct {
	typ         *mediaType
	magics      []*magic
	rootXML     []*rootXML
	extensions  []string
	interpreted bool
}

// rootXML 对应 MimeType.RootXML：按根元素的命名空间与本地名匹配 XML 类型。
type rootXML struct {
	namespaceURI string
	localName    string
}

func newMimeType(t *mediaType) *mimeType { return &mimeType{typ: t} }

func (m *mimeType) name() string { return m.typ.String() }

// addExtension 对应 MimeType.addExtension：保持登记顺序，重复的不再加入。
func (m *mimeType) addExtension(ext string) {
	for _, e := range m.extensions {
		if e == ext {
			return
		}
	}
	m.extensions = append(m.extensions, ext)
}

// getExtension 对应 MimeType.getExtension：第一个登记的扩展名（含点），没有则空串。
func (m *mimeType) getExtension() string {
	if len(m.extensions) == 0 {
		return ""
	}
	return m.extensions[0]
}

func (m *mimeType) addRootXML(namespaceURI, localName string) error {
	if namespaceURI == "" && localName == "" {
		return errBothRootXMLEmpty
	}
	m.rootXML = append(m.rootXML, &rootXML{namespaceURI: namespaceURI, localName: localName})
	return nil
}

// matchesXML 对应 MimeType.matchesXML：空的命名空间与空串等价，本地名要求完全相等。
func (m *mimeType) matchesXML(namespaceURI, localName string) bool {
	for _, x := range m.rootXML {
		if x.matches(namespaceURI, localName) {
			return true
		}
	}
	return false
}

func (x *rootXML) matches(namespaceURI, localName string) bool {
	if x.namespaceURI != "" {
		if x.namespaceURI != namespaceURI {
			return false
		}
	} else if namespaceURI != "" {
		return false
	}
	if x.localName != "" {
		return x.localName == localName
	}
	return localName == ""
}

func (m *mimeType) addMagic(mg *magic) {
	if mg != nil {
		m.magics = append(m.magics, mg)
	}
}
