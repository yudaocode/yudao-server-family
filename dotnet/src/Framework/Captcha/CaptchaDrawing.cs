using System.Reflection;
using System.Text;
using SkiaSharp;

namespace Yudao.Framework.Captcha;

/// <summary>
/// 内嵌的底图、滑块模板与字体，进程内只解码一次；使用时先复制，不修改这里的位图。
/// 底图原样取自 Java 基线 yudao-module-system/src/main/resources/images（MIT 许可，版权与许可文本在
/// Assets/LICENSE-images.txt）；字体为 Noto Sans SC Bold、Noto Sans Bold 的子集（SIL OFL 1.1，许可文本在 Assets/fonts/），
/// 只含验证码用到的汉字、水印「芋道源码」与可打印 ASCII。
/// </summary>
internal sealed class CaptchaAssets
{
    private const string ResourcePrefix = "captcha/";

    private static readonly Lazy<CaptchaAssets> Instance =
        new(Load, LazyThreadSafetyMode.PublicationOnly);

    private CaptchaAssets(
        IReadOnlyList<SKBitmap> originals,
        IReadOnlyList<SKBitmap> blocks,
        IReadOnlyList<SKBitmap> picClicks,
        SKTypeface cjk,
        SKTypeface latin)
    {
        Originals = originals;
        Blocks = blocks;
        PicClicks = picClicks;
        CjkTypeface = cjk;
        LatinTypeface = latin;
    }

    public IReadOnlyList<SKBitmap> Originals { get; }

    public IReadOnlyList<SKBitmap> Blocks { get; }

    public IReadOnlyList<SKBitmap> PicClicks { get; }

    public SKTypeface CjkTypeface { get; }

    public SKTypeface LatinTypeface { get; }

    public static CaptchaAssets Get() => Instance.Value;

    private static CaptchaAssets Load()
    {
        Assembly assembly = typeof(CaptchaAssets).Assembly;
        string[] names = assembly.GetManifestResourceNames();
        return new CaptchaAssets(
            LoadImages(assembly, names, "jigsaw/original"),
            LoadImages(assembly, names, "jigsaw/slidingBlock"),
            LoadImages(assembly, names, "pic-click"),
            LoadFont(assembly, "NotoSansSC-Bold-captcha.ttf", "中文"),
            LoadFont(assembly, "NotoSans-Bold-captcha.ttf", "拉丁"));
    }

    private static List<SKBitmap> LoadImages(Assembly assembly, string[] names, string directory)
    {
        string prefix = ResourcePrefix + directory + "/";
        var matched = names
            .Where(name => name.StartsWith(prefix, StringComparison.Ordinal)
                && name.EndsWith(".png", StringComparison.OrdinalIgnoreCase))
            .Order(StringComparer.Ordinal)
            .ToList();
        if (matched.Count == 0)
        {
            throw new InvalidOperationException($"验证码图片目录 {directory} 为空");
        }
        var images = new List<SKBitmap>(matched.Count);
        foreach (string name in matched)
        {
            using Stream stream = assembly.GetManifestResourceStream(name)
                ?? throw new InvalidOperationException($"读取验证码图片 {name} 失败");
            using SKBitmap? decoded = SKBitmap.Decode(stream)
                ?? throw new InvalidOperationException($"解码验证码图片 {name} 失败");
            // 统一成 RGBA 字节序，后面按字节读写像素
            SKBitmap rgba = decoded.Copy(SKColorType.Rgba8888)
                ?? throw new InvalidOperationException($"转换验证码图片 {name} 失败");
            images.Add(rgba);
        }
        return images;
    }

    private static SKTypeface LoadFont(Assembly assembly, string file, string label)
    {
        string name = ResourcePrefix + "fonts/" + file;
        using Stream stream = assembly.GetManifestResourceStream(name)
            ?? throw new InvalidOperationException($"加载内置{label}字体失败: 找不到 {name}");
        using SKData data = SKData.Create(stream);
        return SKTypeface.FromData(data)
            ?? throw new InvalidOperationException($"加载内置{label}字体失败: 无法解析 {name}");
    }
}

/// <summary>
/// 绘制与编码：文字用 Skia，像素级的抠图与直线按 AJ（Java2D）的算法逐点处理。
/// </summary>
internal static class CaptchaDrawing
{
    public static SKBitmap Clone(SKBitmap source) =>
        source.Copy() ?? throw new InvalidOperationException("复制验证码底图失败");

    public static SKBitmap Pick(IReadOnlyList<SKBitmap> list) =>
        Clone(list[CaptchaCodec.RandomInt(list.Count)]);

    /// <summary>
    /// 字体里缺字形的字符（非 BMP 字符以 U+FFFD 代表）。
    /// </summary>
    public static List<char> MissingGlyphs(SKTypeface typeface, string text)
    {
        var missing = new List<char>();
        using var font = new SKFont(typeface);
        foreach (Rune rune in text.EnumerateRunes())
        {
            if (rune.Value == ' ')
            {
                continue;
            }
            ushort[] glyphs = font.GetGlyphs(rune.ToString());
            if (glyphs.Length == 0 || glyphs[0] == 0)
            {
                missing.Add(rune.IsBmp ? (char)rune.Value : '�');
            }
        }
        return missing;
    }

    /// <summary>
    /// 按 Java2D 语义绘制文字：size 为字号（1pt = 1px），(x, y) 为基线起点，
    /// angle 为绕起点的旋转角（弧度，屏幕坐标顺时针为正）。
    /// </summary>
    public static void DrawText(SKBitmap target, SKTypeface typeface, float size, string text, float x, float y, float angle, byte[] rgb)
    {
        using var canvas = new SKCanvas(target);
        using var font = new SKFont(typeface, size)
        {
            Edging = SKFontEdging.Antialias,
            Hinting = SKFontHinting.None,
            Subpixel = true,
        };
        using var paint = new SKPaint
        {
            Color = new SKColor(rgb[0], rgb[1], rgb[2]),
            IsAntialias = true,
        };
        canvas.Translate(x, y);
        canvas.RotateRadians(angle);
        canvas.DrawText(text, 0, 0, SKTextAlign.Left, font, paint);
    }

    /// <summary>
    /// AJ getEnOrChLength：多字节字符按「中文」计，(HAN_ZI_SIZE / 2) * 中文数 + 5 + 英文数 * 8。
    /// </summary>
    public static int WaterMarkWidth(string text, int halfSize)
    {
        int chinese = 0;
        int english = 0;
        foreach (Rune rune in text.EnumerateRunes())
        {
            if (rune.Utf8SequenceLength > 1)
            {
                chinese++;
            }
            else
            {
                english++;
            }
        }
        return halfSize * chinese + 5 + english * 8;
    }

    /// <summary>
    /// 白色、HAN_ZI_SIZE / 2 字号，位于右下角。
    /// </summary>
    public static void DrawWaterMark(SKBitmap target, SKTypeface typeface, string text, int halfSize)
    {
        if (string.IsNullOrEmpty(text))
        {
            return;
        }
        int x = target.Width - WaterMarkWidth(text, halfSize);
        int y = target.Height - halfSize + 7;
        DrawText(target, typeface, halfSize, text, x, y, 0, [255, 255, 255]);
    }

    public static string PngBase64(SKBitmap source)
    {
        using SKImage image = SKImage.FromBitmap(source);
        using SKData data = image.Encode(SKEncodedImageFormat.Png, 100)
            ?? throw new InvalidOperationException("PNG 编码失败");
        return Convert.ToBase64String(data.AsSpan());
    }

    /// <summary>
    /// JPG 没有透明通道，底图本身不透明；质量 75（ImageIO 默认约 0.75）。
    /// </summary>
    public static string JpgBase64(SKBitmap source)
    {
        using SKImage image = SKImage.FromBitmap(source);
        using SKData data = image.Encode(SKEncodedImageFormat.Jpeg, 75)
            ?? throw new InvalidOperationException("JPG 编码失败");
        return Convert.ToBase64String(data.AsSpan());
    }

    /// <summary>
    /// AJ cutByTemplate：模板不透明处抠出滑块并在底图留下凹槽，半透明边缘与白色混合。
    /// original 与 template 是 RGBA 字节序，jigsaw 是同尺寸的非预乘 RGBA 位图。
    /// </summary>
    public static void CutByTemplate(SKBitmap original, SKBitmap template, SKBitmap jigsaw, int x)
    {
        int originalWidth = original.Width;
        int originalHeight = original.Height;
        int originalStride = original.RowBytes;
        Span<byte> originalPix = original.GetPixelSpan();
        ReadOnlySpan<byte> templatePix = template.GetPixelSpan();
        Span<byte> jigsawPix = jigsaw.GetPixelSpan();
        for (int i = 0; i < template.Width; i++)
        {
            for (int j = 0; j < template.Height; j++)
            {
                int ox = x + i;
                if (ox < 0 || ox >= originalWidth || j >= originalHeight)
                {
                    continue;
                }
                byte alpha = templatePix[j * template.RowBytes + i * 4 + 3];
                int sourceOffset = j * originalStride + ox * 4;
                byte sr = originalPix[sourceOffset];
                byte sg = originalPix[sourceOffset + 1];
                byte sb = originalPix[sourceOffset + 2];
                int jigsawOffset = j * jigsaw.RowBytes + i * 4;
                if (alpha > 200)
                {
                    jigsawPix[jigsawOffset] = sr;
                    jigsawPix[jigsawOffset + 1] = sg;
                    jigsawPix[jigsawOffset + 2] = sb;
                    jigsawPix[jigsawOffset + 3] = alpha;
                    GrooveColor(originalPix, originalStride, originalWidth, originalHeight, ox, j, out byte gr, out byte gg, out byte gb);
                    originalPix[sourceOffset] = gr;
                    originalPix[sourceOffset + 1] = gg;
                    originalPix[sourceOffset + 2] = gb;
                    originalPix[sourceOffset + 3] = 255;
                }
                else if (alpha > 0)
                {
                    double ratio = alpha / 255.0;
                    originalPix[sourceOffset] = Blend(sr, ratio);
                    originalPix[sourceOffset + 1] = Blend(sg, ratio);
                    originalPix[sourceOffset + 2] = Blend(sb, ratio);
                    originalPix[sourceOffset + 3] = 255;
                    jigsawPix[jigsawOffset] = 255;
                    jigsawPix[jigsawOffset + 1] = 255;
                    jigsawPix[jigsawOffset + 2] = 255;
                    jigsawPix[jigsawOffset + 3] = alpha;
                }
            }
        }
    }

    private static byte Blend(byte c, double ratio) => (byte)(c * (1 - ratio) + 255 * ratio);

    /// <summary>
    /// 凹槽色：3×3 邻域按列读取，跳过每列中间一行，6 个像素求和后除以 8。
    /// </summary>
    private static void GrooveColor(ReadOnlySpan<byte> pix, int stride, int width, int height, int x, int y, out byte r, out byte g, out byte b)
    {
        int sumR = 0;
        int sumG = 0;
        int sumB = 0;
        for (int tx = x - 1; tx <= x + 1; tx++)
        {
            for (int row = 0, ty = y - 1; ty <= y + 1; row++, ty++)
            {
                if (row == 1)
                {
                    continue;
                }
                int px = tx;
                int py = ty;
                if (px < 0)
                {
                    px = -px;
                }
                else if (px >= width)
                {
                    px = x;
                }
                if (py < 0)
                {
                    py = -py;
                }
                else if (py >= height)
                {
                    py = y;
                }
                int offset = py * stride + px * 4;
                sumR += pix[offset];
                sumG += pix[offset + 1];
                sumB += pix[offset + 2];
            }
        }
        r = (byte)(sumR / 8);
        g = (byte)(sumG / 8);
        b = (byte)(sumB / 8);
    }

    public static void SetRgb(SKBitmap target, int x, int y, byte[] rgb)
    {
        if (x < 0 || y < 0 || x >= target.Width || y >= target.Height)
        {
            return;
        }
        Span<byte> pix = target.GetPixelSpan();
        int offset = y * target.RowBytes + x * 4;
        pix[offset] = rgb[0];
        pix[offset + 1] = rgb[1];
        pix[offset + 2] = rgb[2];
        pix[offset + 3] = 255;
    }

    /// <summary>
    /// Bresenham 直线（Java2D drawLine，1px）。
    /// </summary>
    public static void DrawLine(SKBitmap target, int x0, int y0, int x1, int y1, byte[] rgb)
    {
        int dx = Math.Abs(x1 - x0);
        int dy = -Math.Abs(y1 - y0);
        int sx = x0 >= x1 ? -1 : 1;
        int sy = y0 >= y1 ? -1 : 1;
        int errorTerm = dx + dy;
        while (true)
        {
            SetRgb(target, x0, y0, rgb);
            if (x0 == x1 && y0 == y1)
            {
                return;
            }
            int doubled = 2 * errorTerm;
            if (doubled >= dy)
            {
                errorTerm += dy;
                x0 += sx;
            }
            if (doubled <= dx)
            {
                errorTerm += dx;
                y0 += sy;
            }
        }
    }
}
