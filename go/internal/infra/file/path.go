package file

import (
	"strings"
	"unicode"
	"unicode/utf8"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/infra/enums"
)

// validateFileName FilePathUtils#validateFileName：空串原样通过；否则必须是合法路径、不含 `/`，且等于
// hutool FileUtil.getName(name)（不带目录）。
func validateFileName(name string) error {
	if name == "" {
		return nil
	}
	if !isPathValid(name) || strings.Contains(name, "/") || name != getName(name) {
		return exception.New(enums.FilePathInvalid)
	}
	return nil
}

// isDirectoryValid FilePathUtils#isDirectoryValid：空串或合法路径。
func isDirectoryValid(directory string) bool {
	return directory == "" || isPathValid(directory)
}

// validatePath FilePathUtils#validatePath：空串或不合法时报「文件路径不正确」。
func validatePath(path string) error {
	if path == "" || !isPathValid(path) {
		return exception.New(enums.FilePathInvalid)
	}
	return nil
}

// isPathValid FilePathUtils#isPathValid：只接受安全的相对路径。不能以 `/`、`\` 开头，不能含 `\` 或 NUL，
// 不能是盘符开头（第一个 UTF-16 字符是 Character#isLetter 且第二个是 `:`），按 `/` 切分后不能有空段、`.`、`..`。
// Java 另用 Paths.get(path).isAbsolute() 兜底，Unix 上只有 `/` 开头才是绝对路径、只有 NUL 抛 InvalidPathException，
// 都已在前面排除。
func isPathValid(path string) bool {
	if strings.HasPrefix(path, "/") || strings.HasPrefix(path, `\`) {
		return false
	}
	if strings.Contains(path, `\`) || strings.Contains(path, "\x00") {
		return false
	}
	if first, size := utf8.DecodeRuneInString(path); first != utf8.RuneError && first <= 0xFFFF && unicode.IsLetter(first) &&
		strings.HasPrefix(path[size:], ":") {
		return false
	}
	for _, segment := range strings.Split(path, "/") {
		if segment == "" || segment == "." || segment == ".." {
			return false
		}
	}
	return true
}

// getName hutool FileUtil.getName：去掉结尾的一个 `/` 或 `\` 后，取最后一个分隔符之后的部分。
func getName(path string) string {
	end := len(path)
	if end == 0 {
		return path
	}
	if isFileSeparator(path[end-1]) {
		end--
	}
	begin := 0
	for i := end - 1; i >= 0; i-- {
		if isFileSeparator(path[i]) {
			begin = i + 1
			break
		}
	}
	return path[begin:end]
}

func isFileSeparator(c byte) bool {
	return c == '/' || c == '\\'
}

// specialSuffixes hutool FileNameUtil.SPECIAL_SUFFIX：按两段取的扩展名。
var specialSuffixes = []string{"tar.bz2", "tar.Z", "tar.gz", "tar.xz"}

// extName hutool FileUtil.extName：最后一个 `.` 之后的部分；倒数两段含 tar.gz 等时取两段；扩展名里有 `/`、`\` 时为空串。
func extName(name string) string {
	index := strings.LastIndex(name, ".")
	if index < 0 {
		return ""
	}
	start := index
	if second := strings.LastIndex(name[:index], "."); second >= 0 {
		start = second + 1
	}
	for _, suffix := range specialSuffixes {
		if strings.Contains(name[start:], suffix) {
			return name[start:]
		}
	}
	ext := name[index+1:]
	if strings.ContainsAny(ext, `/\`) {
		return ""
	}
	return ext
}
