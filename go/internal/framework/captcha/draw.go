package captcha

import (
	"bytes"
	"embed"
	"encoding/base64"
	"fmt"
	"image"
	"image/color"
	"image/draw"
	"image/jpeg"
	"image/png"
	"math"
	"path"
	"sort"
	"unicode/utf8"

	"golang.org/x/image/font"
	"golang.org/x/image/font/opentype"
	"golang.org/x/image/font/sfnt"
	"golang.org/x/image/math/fixed"
)

// 底图原样取自 Java 基线 yudao-module-system/src/main/resources/images（MIT 许可，原版权与许可文本在
// assets/LICENSE-images.txt，随二进制一起内嵌）；
// 字体为 Noto Sans SC Bold、Noto Sans Bold 的子集（SIL OFL 1.1，许可文本在 assets/fonts/），
// 只含验证码用到的汉字、水印「芋道源码」与可打印 ASCII。
//
//go:embed assets
var assets embed.FS

// imageSet 启动时解码好的底图与滑块模板。
type imageSet struct {
	originals []*image.RGBA
	blocks    []*image.RGBA
	picClicks []*image.RGBA
}

func loadImages() (*imageSet, error) {
	load := func(dir string) ([]*image.RGBA, error) {
		entries, err := assets.ReadDir(path.Join("assets", dir))
		if err != nil {
			return nil, err
		}
		names := make([]string, 0, len(entries))
		for _, entry := range entries {
			names = append(names, entry.Name())
		}
		sort.Strings(names)
		var images []*image.RGBA
		for _, name := range names {
			data, err := assets.ReadFile(path.Join("assets", dir, name))
			if err != nil {
				return nil, err
			}
			decoded, err := png.Decode(bytes.NewReader(data))
			if err != nil {
				return nil, fmt.Errorf("解码验证码图片 %s/%s 失败: %w", dir, name, err)
			}
			images = append(images, toRGBA(decoded))
		}
		if len(images) == 0 {
			return nil, fmt.Errorf("验证码图片目录 %s 为空", dir)
		}
		return images, nil
	}
	originals, err := load("jigsaw/original")
	if err != nil {
		return nil, err
	}
	blocks, err := load("jigsaw/slidingBlock")
	if err != nil {
		return nil, err
	}
	picClicks, err := load("pic-click")
	if err != nil {
		return nil, err
	}
	return &imageSet{originals: originals, blocks: blocks, picClicks: picClicks}, nil
}

func toRGBA(source image.Image) *image.RGBA {
	bounds := source.Bounds()
	target := image.NewRGBA(image.Rect(0, 0, bounds.Dx(), bounds.Dy()))
	draw.Draw(target, target.Bounds(), source, bounds.Min, draw.Src)
	return target
}

func clone(source *image.RGBA) *image.RGBA {
	target := image.NewRGBA(source.Rect)
	copy(target.Pix, source.Pix)
	return target
}

func pick(list []*image.RGBA) *image.RGBA {
	return clone(list[randomInt(len(list))])
}

func loadFont(name string) (*opentype.Font, error) {
	data, err := assets.ReadFile(path.Join("assets/fonts", name))
	if err != nil {
		return nil, err
	}
	return opentype.Parse(data)
}

// missingGlyphs 字体里缺字形的字符。
func missingGlyphs(f *opentype.Font, text string) []rune {
	var buffer sfnt.Buffer
	var missing []rune
	for _, r := range text {
		if r == ' ' {
			continue
		}
		index, err := f.GlyphIndex(&buffer, r)
		if err != nil || index == 0 {
			missing = append(missing, r)
		}
	}
	return missing
}

// drawText 按 Java2D 语义绘制文字：size 为字号（1pt = 1px），(x, y) 为基线起点，
// angle 为绕起点的旋转角（弧度，屏幕坐标顺时针为正）。逐字渲染覆盖率后逆旋转最近邻采样。
func drawText(target *image.RGBA, f *opentype.Font, size float64, text string, x, y, angle float64, rgb [3]uint8) {
	face, err := opentype.NewFace(f, &opentype.FaceOptions{Size: size, DPI: 72, Hinting: font.HintingNone})
	if err != nil {
		return
	}
	defer face.Close()
	sin, cos := math.Sincos(angle)
	pen := fixed.Int26_6(0)
	previous := rune(-1)
	for _, r := range text {
		if previous >= 0 {
			pen += face.Kern(previous, r)
		}
		previous = r
		dr, mask, maskPoint, advance, ok := face.Glyph(fixed.Point26_6{X: pen, Y: 0}, r)
		pen += advance
		if !ok || dr.Empty() {
			continue
		}
		corners := [][2]float64{
			{float64(dr.Min.X), float64(dr.Min.Y)}, {float64(dr.Max.X), float64(dr.Min.Y)},
			{float64(dr.Min.X), float64(dr.Max.Y)}, {float64(dr.Max.X), float64(dr.Max.Y)},
		}
		minX, minY, maxX, maxY := math.Inf(1), math.Inf(1), math.Inf(-1), math.Inf(-1)
		for _, corner := range corners {
			rx := x + corner[0]*cos - corner[1]*sin
			ry := y + corner[0]*sin + corner[1]*cos
			minX, maxX = math.Min(minX, rx), math.Max(maxX, rx)
			minY, maxY = math.Min(minY, ry), math.Max(maxY, ry)
		}
		bounds := target.Bounds()
		for ty := max(int(math.Floor(minY)), bounds.Min.Y); ty < min(int(math.Ceil(maxY)), bounds.Max.Y); ty++ {
			for tx := max(int(math.Floor(minX)), bounds.Min.X); tx < min(int(math.Ceil(maxX)), bounds.Max.X); tx++ {
				dx := float64(tx) + 0.5 - x
				dy := float64(ty) + 0.5 - y
				sx := int(math.Floor(dx*cos + dy*sin))
				sy := int(math.Floor(-dx*sin + dy*cos))
				if sx < dr.Min.X || sx >= dr.Max.X || sy < dr.Min.Y || sy >= dr.Max.Y {
					continue
				}
				_, _, _, a := mask.At(maskPoint.X+sx-dr.Min.X, maskPoint.Y+sy-dr.Min.Y).RGBA()
				if a == 0 {
					continue
				}
				alpha := float64(a) / 0xffff
				offset := target.PixOffset(tx, ty)
				for channel := 0; channel < 3; channel++ {
					base := float64(target.Pix[offset+channel])
					target.Pix[offset+channel] = uint8(math.Round(base + (float64(rgb[channel])-base)*alpha))
				}
			}
		}
	}
}

// waterMarkWidth AJ getEnOrChLength：多字节字符按「中文」计，(HAN_ZI_SIZE / 2) * 中文数 + 5 + 英文数 * 8。
func waterMarkWidth(text string, halfSize int) int {
	chinese, english := 0, 0
	for _, r := range text {
		if utf8.RuneLen(r) > 1 {
			chinese++
		} else {
			english++
		}
	}
	return halfSize*chinese + 5 + english*8
}

// drawWaterMark 白色、HAN_ZI_SIZE / 2 字号，位于右下角。
func drawWaterMark(target *image.RGBA, f *opentype.Font, text string, halfSize int) {
	if f == nil || text == "" {
		return
	}
	x := target.Bounds().Dx() - waterMarkWidth(text, halfSize)
	y := target.Bounds().Dy() - halfSize + 7
	drawText(target, f, float64(halfSize), text, float64(x), float64(y), 0, [3]uint8{255, 255, 255})
}

func pngBase64(source image.Image) (string, error) {
	var buffer bytes.Buffer
	if err := png.Encode(&buffer, source); err != nil {
		return "", err
	}
	return base64.StdEncoding.EncodeToString(buffer.Bytes()), nil
}

// jpgBase64 JPG 没有透明通道，先铺到不透明底上（ImageIO 默认质量约 0.75）。
func jpgBase64(source *image.RGBA) (string, error) {
	opaque := image.NewRGBA(source.Rect)
	for i := 0; i < len(source.Pix); i += 4 {
		opaque.Pix[i], opaque.Pix[i+1], opaque.Pix[i+2], opaque.Pix[i+3] = source.Pix[i], source.Pix[i+1], source.Pix[i+2], 255
	}
	var buffer bytes.Buffer
	if err := jpeg.Encode(&buffer, opaque, &jpeg.Options{Quality: 75}); err != nil {
		return "", err
	}
	return base64.StdEncoding.EncodeToString(buffer.Bytes()), nil
}

func setRGB(target *image.RGBA, x, y int, rgb [3]uint8) {
	if !(image.Point{X: x, Y: y}.In(target.Rect)) {
		return
	}
	target.SetRGBA(x, y, color.RGBA{R: rgb[0], G: rgb[1], B: rgb[2], A: 255})
}

// drawLine Bresenham 直线（Java2D drawLine，1px）。
func drawLine(target *image.RGBA, x0, y0, x1, y1 int, rgb [3]uint8) {
	dx := abs(x1 - x0)
	dy := -abs(y1 - y0)
	sx, sy := 1, 1
	if x0 >= x1 {
		sx = -1
	}
	if y0 >= y1 {
		sy = -1
	}
	errorTerm := dx + dy
	for {
		setRGB(target, x0, y0, rgb)
		if x0 == x1 && y0 == y1 {
			return
		}
		doubled := 2 * errorTerm
		if doubled >= dy {
			errorTerm += dy
			x0 += sx
		}
		if doubled <= dx {
			errorTerm += dx
			y0 += sy
		}
	}
}

func abs(v int) int {
	if v < 0 {
		return -v
	}
	return v
}
