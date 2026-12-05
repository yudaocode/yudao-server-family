// Package captcha 图片验证码引擎，按 AJ-Captcha 2.0.0 的 BlockPuzzleCaptchaServiceImpl、ClickWordCaptchaServiceImpl
// 与 yudao 的 PictureWordCaptchaServiceImpl 自实现：挑战生成、距离或坐标判定、过期与原子消费、登录票据。
//
// 键格式与 Java 一致：一级 `RUNNING:CAPTCHA:{token}`（120 秒），二级 `RUNNING:CAPTCHA:second-{AES(token---明文)}`
// （180 秒，值为 token）。与 AJ 不同的防御性处理（响应格式不变）：一级挑战与二级票据都用原子的取出并删除，
// 并发请求只有一个能通过；token 必须是本引擎生成的 32 位小写十六进制，一级与二级键不会互相顶替；
// 坐标按 int64 比较并限制在 310×155 的图片内；文字点选的点数必须与挑战一致。
// 未实现 AJ 的请求频率限制（Java 基线 req-frequency-limit-enable: false）。
//
// 引擎只依赖 Store，Redis 适配在 framework/redis；HTTP 接口、配置和登录时的二次校验在 system。
package captcha

import (
	"context"
	"fmt"
	"image"
	"image/color"
	"math"
	"strings"
	"time"

	"github.com/google/uuid"
	"golang.org/x/image/font/opentype"
)

// Type 验证码类型，对应前端 captchaType 与 aj.captcha.type。
type Type string

const (
	BlockPuzzle Type = "blockPuzzle"
	ClickWord   Type = "clickWord"
	PictureWord Type = "pictureWord"
)

// ParseType 只接受三种单一类型（一次部署配置一种）。
func ParseType(value string) (Type, bool) {
	switch Type(value) {
	case BlockPuzzle, ClickWord, PictureWord:
		return Type(value), true
	}
	return "", false
}

const (
	keyPrefix       = "RUNNING:CAPTCHA:"
	secondKeyPrefix = "RUNNING:CAPTCHA:second-"
	expires         = 120 * time.Second
	secondExpires   = 180 * time.Second
	// slipOffset slip-offset 默认 5。
	slipOffset = 5
	// hanZiSize font-size 默认 25，水印字号为其一半。
	hanZiSize     = 25
	hanZiSizeHalf = hanZiSize / 2
	imageWidth    = 310
	imageHeight   = 155
	wordCount     = 4
	pictureChars  = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
	// CaptchaInvalid RepCodeEnum.API_CAPTCHA_INVALID 的文案。
	CaptchaInvalid = "验证码已失效，请重新获取"
)

// hanZi AJ ClickWordCaptchaServiceImpl.HAN_ZI。
const hanZi = "的一了是我不在人们有来他这上着个地到大里说就去子得也和那要下看天时过出小么起你都把好还多没为又可家学只以主会样年想生同老中十从自面前头道它后然走很像见两用她国动进成回什边作对开而己些现山民候经发工向事命给长水几义三声于高手知理眼志点心战二问但身方实吃做叫当住听革打呢真全才四已所敌之最光产情路分总条白话东席次亲如被花口放儿常气五第使写军吧文运再果怎定许快明行因别飞外树物活部门无往船望新带队先力完却站代员机更九您每风级跟笑啊孩万少直意夜比阶连车重便斗马哪化太指变社似士者干石满日决百原拿群究各六本思解立河村八难早论吗根共让相研今其书坐接应关信觉步反处记将千找争领或师结块跑谁草越字加脚紧爱等习阵怕月青半火法题建赶位唱海七女任件感准张团屋离色脸片科倒睛利世刚且由送切星导晚表够整认响雪流未场该并底深刻平伟忙提确近亮轻讲农古黑告界拉名呀土清阳照办史改历转画造嘴此治北必服雨穿内识验传业菜爬睡兴形量咱观苦体众通冲合破友度术饭公旁房极南枪读沙岁线野坚空收算至政城劳落钱特围弟胜教热展包歌类渐强数乡呼性音答哥际旧神座章帮啦受系令跳非何牛取入岸敢掉忽种装顶急林停息句区衣般报叶压慢叔背细"

// Store 验证码的键值存储（AJ CaptchaCacheService）。
type Store interface {
	// Set 写入并设置过期时间。
	Set(ctx context.Context, key, value string, ttl time.Duration) error
	// Take 原子地读取并删除（GETDEL），同一个键并发调用时只有一个拿到值。
	Take(ctx context.Context, key string) (value string, ok bool, err error)
	// Delete 删除，返回删除前是否存在。
	Delete(ctx context.Context, key string) (bool, error)
}

// RepError AJ RepCodeEnum 的失败响应。
type RepError struct {
	Code string
	Msg  string
}

func repBlank(field string) *RepError { return &RepError{"0011", field + "不能为空"} }
func repInvalid() *RepError           { return &RepError{"6110", CaptchaInvalid} }
func repCoordinate() *RepError        { return &RepError{"6111", "验证失败"} }
func repFailed() *RepError            { return &RepError{"6112", "获取验证码失败,请联系管理员"} }
func repError(msg string) *RepError   { return &RepError{"0001", msg} }

// Blank 「{field}不能为空」（RepCodeEnum.NULL_ERROR）。
func Blank(field string) *RepError { return repBlank(field) }

// Generated get 的结果（repData 中有值的字段）。
type Generated struct {
	OriginalImageBase64 string
	JigsawImageBase64   *string
	WordList            []string
	Token               string
	SecretKey           string
}

// Engine 一次部署一种类型的验证码引擎。
type Engine struct {
	kind      Type
	waterMark string
	cjk       *opentype.Font
	latin     *opentype.Font
	images    *imageSet
	store     Store
}

// NewEngine 加载内置素材。水印含字体缺失的字形时返回 missing，供调用方告警。
func NewEngine(kind Type, waterMark string, store Store) (engine *Engine, missing []rune, err error) {
	images, err := loadImages()
	if err != nil {
		return nil, nil, err
	}
	cjk, err := loadFont("NotoSansSC-Bold-captcha.ttf")
	if err != nil {
		return nil, nil, fmt.Errorf("加载内置中文字体失败: %w", err)
	}
	latin, err := loadFont("NotoSans-Bold-captcha.ttf")
	if err != nil {
		return nil, nil, fmt.Errorf("加载内置拉丁字体失败: %w", err)
	}
	return &Engine{kind: kind, waterMark: waterMark, cjk: cjk, latin: latin, images: images, store: store},
		missingGlyphs(cjk, waterMark), nil
}

// Type 本部署启用的类型。
func (e *Engine) Type() Type {
	return e.kind
}

func newToken() string {
	return strings.ReplaceAll(uuid.NewString(), "-", "")
}

// Get 生成挑战并写入一级键。
func (e *Engine) Get(ctx context.Context) (*Generated, *RepError, error) {
	var (
		generated *Generated
		value     string
		rep       *RepError
	)
	switch e.kind {
	case BlockPuzzle:
		generated, value, rep = e.blockPuzzle()
	case ClickWord:
		generated, value, rep = e.clickWord()
	case PictureWord:
		generated, value, rep = e.pictureWord()
	default:
		return nil, nil, fmt.Errorf("未知的验证码类型 %s", e.kind)
	}
	if rep != nil {
		return nil, rep, nil
	}
	if err := e.store.Set(ctx, keyPrefix+generated.Token, value, expires); err != nil {
		return nil, nil, err
	}
	return generated, nil, nil
}

// blockPuzzle 滑块拼图：x ∈ [200, W-w)，y 固定 5（模板与底图同高）。干扰项 interference-options 基线为 0，不绘制。
func (e *Engine) blockPuzzle() (*Generated, string, *RepError) {
	original := pick(e.images.originals)
	drawWaterMark(original, e.cjk, e.waterMark, hanZiSizeHalf)
	template := e.images.blocks[randomInt(len(e.images.blocks))]
	width, height := original.Bounds().Dx(), original.Bounds().Dy()
	blockWidth, blockHeight := template.Bounds().Dx(), template.Bounds().Dy()
	x := 5
	if width-blockWidth > 0 {
		span := width - blockWidth - 200
		if span <= 0 {
			return nil, "", repFailed()
		}
		x = randomInt(span) + 200
	}
	y := 5
	if height-blockHeight > 0 {
		y = randomInt(height-blockHeight) + 5
	}
	jigsaw := image.NewNRGBA(template.Bounds())
	cutByTemplate(original, template, jigsaw, x)
	originalBase64, err := jpgBase64(original)
	if err != nil {
		return nil, "", repFailed()
	}
	jigsawBase64, err := pngBase64(jigsaw)
	if err != nil {
		return nil, "", repFailed()
	}
	secretKey := generateKey()
	generated := &Generated{
		OriginalImageBase64: originalBase64,
		JigsawImageBase64:   &jigsawBase64,
		Token:               newToken(),
		SecretKey:           secretKey,
	}
	return generated, point{SecretKey: secretKey, X: int32(x), Y: int32(y)}.json(), nil
}

// cutByTemplate AJ cutByTemplate：模板不透明处抠出滑块并在底图留下凹槽，半透明边缘与白色混合。
func cutByTemplate(original, template *image.RGBA, jigsaw *image.NRGBA, x int) {
	ow, oh := original.Bounds().Dx(), original.Bounds().Dy()
	for i := 0; i < template.Bounds().Dx(); i++ {
		for j := 0; j < template.Bounds().Dy(); j++ {
			ox := x + i
			if ox < 0 || ox >= ow || j >= oh {
				continue
			}
			alpha := template.RGBAAt(i, j).A
			source := original.RGBAAt(ox, j)
			switch {
			case alpha > 200:
				jigsaw.Pix[jigsaw.PixOffset(i, j)+0] = source.R
				jigsaw.Pix[jigsaw.PixOffset(i, j)+1] = source.G
				jigsaw.Pix[jigsaw.PixOffset(i, j)+2] = source.B
				jigsaw.Pix[jigsaw.PixOffset(i, j)+3] = alpha
				groove := grooveColor(original, ox, j)
				original.SetRGBA(ox, j, groove)
			case alpha > 0:
				ratio := float64(alpha) / 255
				blend := func(c uint8) uint8 { return uint8(float64(c)*(1-ratio) + 255*ratio) }
				original.Pix[original.PixOffset(ox, j)+0] = blend(source.R)
				original.Pix[original.PixOffset(ox, j)+1] = blend(source.G)
				original.Pix[original.PixOffset(ox, j)+2] = blend(source.B)
				original.Pix[original.PixOffset(ox, j)+3] = 255
				offset := jigsaw.PixOffset(i, j)
				jigsaw.Pix[offset], jigsaw.Pix[offset+1], jigsaw.Pix[offset+2], jigsaw.Pix[offset+3] = 255, 255, 255, alpha
			}
		}
	}
}

// grooveColor 凹槽色：3×3 邻域按列读取，跳过每列中间一行，6 个像素求和后除以 8。
func grooveColor(source *image.RGBA, x, y int) color.RGBA {
	width, height := source.Bounds().Dx(), source.Bounds().Dy()
	var r, g, b int
	for tx := x - 1; tx <= x+1; tx++ {
		for row, ty := 0, y-1; ty <= y+1; row, ty = row+1, ty+1 {
			if row == 1 {
				continue
			}
			px, py := tx, ty
			if px < 0 {
				px = -px
			} else if px >= width {
				px = x
			}
			if py < 0 {
				py = -py
			} else if py >= height {
				py = y
			}
			pixel := source.RGBAAt(px, py)
			r += int(pixel.R)
			g += int(pixel.G)
			b += int(pixel.B)
		}
	}
	return color.RGBA{R: uint8(r / 8), G: uint8(g / 8), B: uint8(b / 8), A: 255}
}

// clickWord 文字点选：4 个字按列分布，随机去掉前 3 个中的一个，其余 3 个按从左到右的顺序作为答案。
func (e *Engine) clickWord() (*Generated, string, *RepError) {
	canvas := pick(e.images.picClicks)
	width, height := canvas.Bounds().Dx(), canvas.Bounds().Dy()
	skip := randomRange(1, wordCount) - 1
	chars := []rune(hanZi)
	picked := make([]rune, 0, wordCount)
	seen := map[rune]bool{}
	for len(picked) < wordCount {
		r := chars[randomInt(len(chars))]
		if !seen[r] {
			seen[r] = true
			picked = append(picked, r)
		}
	}
	secretKey := generateKey()
	average := width / (wordCount + 1)
	var words []string
	var points []string
	for i, word := range picked {
		var x int
		if i == 0 {
			x = randomRange(hanZiSizeHalf+1, average-hanZiSizeHalf)
		} else {
			x = randomRange(average*i+hanZiSizeHalf, average*i+average-hanZiSizeHalf)
		}
		y := randomRange(hanZiSize, height-hanZiSize)
		rgb := [3]uint8{uint8(randomRange(1, 255)), uint8(randomRange(1, 255)), uint8(randomRange(1, 255))}
		angle := float64(randomRange(-45, 45)) * math.Pi / 180
		drawText(canvas, e.cjk, hanZiSize, string(word), float64(x), float64(y), angle, rgb)
		if i != skip {
			words = append(words, string(word))
			points = append(points, point{SecretKey: secretKey, X: int32(x), Y: int32(y)}.json())
		}
	}
	drawWaterMark(canvas, e.cjk, e.waterMark, hanZiSizeHalf)
	encoded, err := pngBase64(canvas)
	if err != nil {
		return nil, "", repFailed()
	}
	generated := &Generated{OriginalImageBase64: encoded, WordList: words, Token: newToken(), SecretKey: secretKey}
	return generated, "[" + strings.Join(points, ",") + "]", nil
}

// pictureWord 图片文字：4 位大写字母数字，120×40，干扰线与噪点（yudao PictureWordCaptchaServiceImpl）。
func (e *Engine) pictureWord() (*Generated, string, *RepError) {
	text := make([]byte, 4)
	for i := range text {
		text[i] = pictureChars[randomInt(len(pictureChars))]
	}
	const width, height = 120, 40
	randomColor := func(min, max int) [3]uint8 {
		return [3]uint8{uint8(randomRange(min, max)), uint8(randomRange(min, max)), uint8(randomRange(min, max))}
	}
	canvas := image.NewRGBA(image.Rect(0, 0, width, height))
	background := randomColor(200, 250)
	for y := 0; y < height; y++ {
		for x := 0; x < width; x++ {
			setRGB(canvas, x, y, background)
		}
	}
	for i := 0; i < 10; i++ {
		drawLine(canvas, randomInt(width), randomInt(height), randomInt(width), randomInt(height), randomColor(100, 200))
	}
	for i, ch := range string(text) {
		x := 20 + 20*i
		y := 24 + randomInt(8)
		angle := float64(randomRange(-45, 45)) * math.Pi / 180
		drawText(canvas, e.latin, 24, string(ch), float64(x), float64(y), angle, randomColor(20, 130))
	}
	for i := 0; i < 100; i++ {
		setRGB(canvas, randomInt(width), randomInt(height), randomColor(0, 255))
	}
	encoded, err := pngBase64(canvas)
	if err != nil {
		return nil, "", repFailed()
	}
	secretKey := generateKey()
	generated := &Generated{OriginalImageBase64: encoded, Token: newToken(), SecretKey: secretKey}
	return generated, string(text) + "," + secretKey, nil
}

// isGeneratedToken 本引擎生成的挑战 token：32 位小写十六进制。
func isGeneratedToken(token string) bool {
	if len(token) != 32 {
		return false
	}
	for _, c := range token {
		if !(c >= '0' && c <= '9') && !(c >= 'a' && c <= 'f') {
			return false
		}
	}
	return true
}

// Check 一次校验：原子取出一级挑战并判定，通过后写入二级票据。rep 非空为 AJ 的失败响应；
// err 为 Java 侧会落入 500 的情况（例如解密结果为空后 NPE）或存储故障。
func (e *Engine) Check(ctx context.Context, token string, pointJSON *string) (*RepError, error) {
	if !isGeneratedToken(token) {
		return repInvalid(), nil
	}
	stored, ok, err := e.store.Take(ctx, keyPrefix+token)
	if err != nil {
		return nil, err
	}
	if !ok {
		return repInvalid(), nil
	}
	var plain, secretKey string
	if e.kind == PictureWord {
		code, key, _ := strings.Cut(stored, ",")
		secretKey = key
		if pointJSON == nil || !strings.EqualFold(code, *pointJSON) {
			return repCoordinate(), nil
		}
		plain = *pointJSON
	} else {
		var expected []optionalPoint
		if e.kind == BlockPuzzle {
			p, ok := parsePoint(stored)
			expected = []optionalPoint{{point: p, ok: ok}}
		} else {
			expected = parsePoints(stored)
		}
		if len(expected) == 0 || !expected[0].ok {
			return nil, fmt.Errorf("验证码缓存格式不正确")
		}
		secretKey = expected[0].point.SecretKey
		input := ""
		if pointJSON != nil {
			input = *pointJSON
		}
		decrypted, ok, err := decrypt(input, secretKey)
		if err != nil {
			return repError(err.Error()), nil
		}
		if !ok {
			return nil, fmt.Errorf("验证码坐标为空")
		}
		var actual []optionalPoint
		if e.kind == BlockPuzzle {
			p, ok := parsePoint(decrypted)
			actual = []optionalPoint{{point: p, ok: ok}}
		} else {
			actual = parsePoints(decrypted)
		}
		if len(actual) != len(expected) {
			return repCoordinate(), nil
		}
		tolerance := int64(hanZiSize)
		if e.kind == BlockPuzzle {
			tolerance = slipOffset
		}
		for i := range expected {
			if !expected[i].ok {
				return nil, fmt.Errorf("验证码缓存格式不正确")
			}
			if !actual[i].ok {
				return nil, fmt.Errorf("验证码坐标格式不正确")
			}
			if !pointMatches(e.kind, actual[i].point, expected[i].point, tolerance) {
				return repCoordinate(), nil
			}
		}
		plain = decrypted
	}
	value, err := encrypt(token+"---"+plain, secretKey)
	if err != nil {
		return repError(err.Error()), nil
	}
	if err := e.store.Set(ctx, secondKeyPrefix+value, token, secondExpires); err != nil {
		return nil, err
	}
	return nil, nil
}

// pointMatches 坐标在图片范围内，且与挑战的差值不超过容差（int64 计算，不会溢出）。
func pointMatches(kind Type, actual, expected point, tolerance int64) bool {
	x, y := int64(actual.X), int64(actual.Y)
	ex, ey := int64(expected.X), int64(expected.Y)
	if x < 0 || x > imageWidth || y < 0 || y > imageHeight {
		return false
	}
	if kind == BlockPuzzle {
		return absInt64(x-ex) <= tolerance && y == ey
	}
	return absInt64(x-ex) <= tolerance && absInt64(y-ey) <= tolerance
}

func absInt64(v int64) int64 {
	if v < 0 {
		return -v
	}
	return v
}

// Verification 二次校验（AbstractCaptchaService#verification）：二级票据存在即删除并通过。
// 用删除结果判断，并发重放时只有一个请求能通过（Java 是 EXISTS + DEL 两步）。不通过时返回 repMsg。
func (e *Engine) Verification(ctx context.Context, captchaVerification string) (message string, passed bool, err error) {
	if strings.TrimSpace(captchaVerification) == "" {
		return "captchaVerification不能为空", false, nil
	}
	deleted, err := e.store.Delete(ctx, secondKeyPrefix+captchaVerification)
	if err != nil {
		return "", false, err
	}
	if !deleted {
		return CaptchaInvalid, false, nil
	}
	return "", true, nil
}
