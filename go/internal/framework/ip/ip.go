// Package ip 地区与 IP 归属地（Java yudao-spring-boot-starter-biz-ip 的 AreaUtils、IPUtils）。
//
// area.csv（地区树）与 ip2region.xdb（ip2region v2 格式，只含 IPv4，区域字段是地区编号）原样取自 Java 基线
// 9be291b8 的 resources，随二进制内嵌，第一次使用时加载（见同目录 NOTICE）。
package ip

import (
	_ "embed"
	"encoding/binary"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"sync"
)

const (
	// IDGlobal 全球（Area.ID_GLOBAL）。
	IDGlobal int32 = 0
	// IDChina 中国（Area.ID_CHINA）。
	IDChina int32 = 1
	// areaTypeCount AreaTypeEnum 的取值个数（国家、省份、城市、地区），format 用它防止死循环。
	areaTypeCount = 4
)

//go:embed area.csv
var areaCSV string

//go:embed ip2region.xdb
var xdb []byte

// Area 一个地区节点。Children 按 area.csv 的行序。
type Area struct {
	ID       int32
	Name     string
	Type     int32
	Parent   *Area
	Children []*Area
}

var loadAreas = sync.OnceValue(func() map[int32]*Area {
	areas := map[int32]*Area{IDGlobal: {ID: IDGlobal, Name: "全球"}}
	type link struct{ id, parent int32 }
	var links []link
	lines := strings.Split(areaCSV, "\n")
	for _, line := range lines[1:] { // 第一行是表头
		line = strings.TrimSuffix(line, "\r")
		if line == "" {
			continue
		}
		fields := strings.Split(line, ",")
		id, typ, parent := mustInt(fields[0]), mustInt(fields[2]), mustInt(fields[3])
		areas[id] = &Area{ID: id, Name: fields[1], Type: typ}
		links = append(links, link{id, parent})
	}
	// 第二遍按行序建立父子关系（Area 没有 parentId 字段）
	for _, l := range links {
		area, parent := areas[l.id], areas[l.parent]
		if area == parent || parent == nil {
			panic(fmt.Sprintf("area.csv：%d 的父节点 %d 不合法", l.id, l.parent))
		}
		area.Parent = parent
		parent.Children = append(parent.Children, area)
	}
	return areas
})

func mustInt(text string) int32 {
	value, err := strconv.ParseInt(text, 10, 32)
	if err != nil {
		panic("area.csv 的编号不是整数：" + text)
	}
	return int32(value)
}

// GetArea AreaUtils#getArea：不存在为 nil。
func GetArea(id int32) *Area {
	return loadAreas()[id]
}

// Format AreaUtils#format(id)：自下而上用空格连接名称，父节点是全球或中国时停止，最多 4 级；地区不存在时 ok 为 false。
func Format(id int32) (string, bool) {
	area := GetArea(id)
	if area == nil {
		return "", false
	}
	names := []string{}
	for i := 0; i < areaTypeCount; i++ {
		names = append([]string{area.Name}, names...)
		area = area.Parent
		if area == nil || area.ID == IDGlobal || area.ID == IDChina {
			break
		}
	}
	return strings.Join(names, " "), true
}

// ========== ip2region v2 XDB（ip2region 2.7.0 Searcher） ==========

const (
	headerLength     = 256
	vectorIndexCols  = 256
	vectorIndexSize  = 8
	segmentIndexSize = 14
)

// GetAreaID IPUtils#getAreaId(String)：按 Java String#trim 去掉首尾不大于 U+0020 的字符（U+00A0、U+2003 等保留），
// 经 Searcher#search(String) 查到区域字段后按 Integer#parseInt 解析。IP 不合法（含 IPv6）、查不到或区域不是整数时
// 返回 Java 对应异常的文案（Java 由 GlobalExceptionHandler 按系统异常处理）。
func GetAreaID(ip string) (int32, error) {
	value, err := checkIP(strings.TrimFunc(ip, func(r rune) bool { return r <= ' ' }))
	if err != nil {
		return 0, err
	}
	region, ok := search(value)
	if !ok {
		return 0, errors.New("ip2region 查不到该 IP 的区域：Cannot parse null string")
	}
	id, ok := parseJavaInt(region)
	if !ok {
		return 0, numberFormat(region)
	}
	return id, nil
}

var shiftIndex = [4]uint{24, 16, 8, 0}

// checkIP Searcher#checkIP：按 `.` 拆分（String#split 丢弃末尾的空串），必须是 4 段；每段按 Integer#parseInt 解析，
// 大于 255 报错，负数不拦截（按 long 左移后截取低 32 位）。
func checkIP(ip string) (uint32, error) {
	parts := strings.Split(ip, ".")
	if len(parts) > 1 {
		for len(parts) > 0 && parts[len(parts)-1] == "" {
			parts = parts[:len(parts)-1]
		}
	}
	if len(parts) != 4 {
		return 0, fmt.Errorf("invalid ip address `%s`", ip)
	}
	var value int64
	for i, part := range parts {
		n, ok := parseJavaInt(part)
		if !ok {
			return 0, numberFormat(part)
		}
		if n > 255 {
			return 0, fmt.Errorf("ip part `%s` should be less then 256", part)
		}
		value |= int64(n) << shiftIndex[i]
	}
	return uint32(value & 0xFFFFFFFF), nil
}

func numberFormat(text string) error {
	return fmt.Errorf("For input string: \"%s\"", text)
}

// search Searcher#search(long)：按向量索引定位段索引区间，再二分查找；找不到时 ok 为 false。
func search(ip uint32) (string, bool) {
	il0, il1 := int(ip>>24&0xFF), int(ip>>16&0xFF)
	index := headerLength + il0*vectorIndexCols*vectorIndexSize + il1*vectorIndexSize
	start, end := int(int32(binary.LittleEndian.Uint32(xdb[index:]))), int(int32(binary.LittleEndian.Uint32(xdb[index+4:])))
	low, high := 0, (end-start)/segmentIndexSize
	for low <= high {
		middle := (low + high) >> 1
		offset := start + middle*segmentIndexSize
		if ip < binary.LittleEndian.Uint32(xdb[offset:]) {
			high = middle - 1
		} else if ip > binary.LittleEndian.Uint32(xdb[offset+4:]) {
			low = middle + 1
		} else {
			length := int(binary.LittleEndian.Uint16(xdb[offset+8:]))
			pointer := int(binary.LittleEndian.Uint32(xdb[offset+10:]))
			return string(xdb[pointer : pointer+length]), true
		}
	}
	return "", false
}

// javaDigitZeros JDK 17 Character#digit(c, 10) 认可的 BMP 十进制数字：37 段、每段 10 个连续码点，这里是各段 0 的码点
// （testdata/digits-jdk17.txt 为 JDK 17.0.17 枚举结果）。
var javaDigitZeros = [...]rune{
	0x0030, 0x0660, 0x06F0, 0x07C0, 0x0966, 0x09E6, 0x0A66, 0x0AE6, 0x0B66, 0x0BE6, 0x0C66, 0x0CE6,
	0x0D66, 0x0DE6, 0x0E50, 0x0ED0, 0x0F20, 0x1040, 0x1090, 0x17E0, 0x1810, 0x1946, 0x19D0, 0x1A80,
	0x1A90, 0x1B50, 0x1BB0, 0x1C40, 0x1C50, 0xA620, 0xA8D0, 0xA900, 0xA9D0, 0xA9F0, 0xAA50, 0xABF0,
	0xFF10,
}

func javaDigit(r rune) (int32, bool) {
	for _, zero := range javaDigitZeros {
		if r >= zero && r < zero+10 {
			return r - zero, true
		}
	}
	return 0, false
}

// parseJavaInt JDK 17 Integer#parseInt(s, 10)：可带一个 `+`、`-`，数字按 Character#digit（BMP 外的字符在 Java 里是
// 代理对，不是数字），超出 int 范围失败。与 Java 一样按负数累加。
func parseJavaInt(text string) (int32, bool) {
	negative := false
	digits := text
	if text != "" && text[0] < '0' {
		switch text[0] {
		case '-':
			negative = true
		case '+':
		default:
			return 0, false
		}
		digits = text[1:]
	}
	if digits == "" {
		return 0, false
	}
	limit := -int64(1<<31 - 1)
	if negative {
		limit = -(1 << 31)
	}
	var result int64
	for _, r := range digits {
		digit, ok := javaDigit(r)
		if !ok {
			return 0, false
		}
		result = result*10 - int64(digit)
		if result < limit {
			return 0, false
		}
	}
	if negative {
		return int32(result), true
	}
	return int32(-result), true
}
