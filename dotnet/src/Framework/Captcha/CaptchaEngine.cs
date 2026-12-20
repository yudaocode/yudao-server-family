using System.Globalization;
using SkiaSharp;

namespace Yudao.Framework.Captcha;

/// <summary>
/// 图片验证码引擎，按 AJ-Captcha 2.0.0 的 BlockPuzzleCaptchaServiceImpl、ClickWordCaptchaServiceImpl
/// 与 yudao 的 PictureWordCaptchaServiceImpl 自实现：挑战生成、距离或坐标判定、过期与原子消费、登录票据。
/// 与 Go 实现行为一致。
///
/// 键格式与 Java 一致：一级 `RUNNING:CAPTCHA:{token}`（120 秒），二级 `RUNNING:CAPTCHA:second-{AES(token---明文)}`
/// （180 秒，值为 token）。与 AJ 不同的防御性处理（响应格式不变）：一级挑战与二级票据都用原子的取出并删除，
/// 并发请求只有一个能通过；token 必须是本引擎生成的 32 位小写十六进制，一级与二级键不会互相顶替；
/// 坐标按 long 比较并限制在 310×155 的图片内；文字点选的点数必须与挑战一致。
/// 未实现 AJ 的请求频率限制（Java 基线 req-frequency-limit-enable: false）。
/// 一次部署一种类型；HTTP 接口、配置和登录时的二次校验在业务模块。
/// </summary>
public sealed class CaptchaEngine
{
    /// <summary>
    /// RepCodeEnum.API_CAPTCHA_INVALID 的文案。
    /// </summary>
    public const string CaptchaInvalid = "验证码已失效，请重新获取";

    internal const string KeyPrefix = "RUNNING:CAPTCHA:";
    internal const string SecondKeyPrefix = "RUNNING:CAPTCHA:second-";
    internal const int ImageWidth = 310;
    internal const int ImageHeight = 155;

    private static readonly TimeSpan Expires = TimeSpan.FromSeconds(120);
    private static readonly TimeSpan SecondExpires = TimeSpan.FromSeconds(180);

    // slip-offset 默认 5
    private const int SlipOffset = 5;

    // font-size 默认 25，水印字号为其一半
    private const int HanZiSize = 25;
    private const int HanZiSizeHalf = HanZiSize / 2;
    private const int WordCount = 4;
    internal const string PictureChars = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";

    // AJ ClickWordCaptchaServiceImpl.HAN_ZI
    internal const string HanZi = "的一了是我不在人们有来他这上着个地到大里说就去子得也和那要下看天时过出小么起你都把好还多没为又可家学只以主会样年想生同老中十从自面前头道它后然走很像见两用她国动进成回什边作对开而己些现山民候经发工向事命给长水几义三声于高手知理眼志点心战二问但身方实吃做叫当住听革打呢真全才四已所敌之最光产情路分总条白话东席次亲如被花口放儿常气五第使写军吧文运再果怎定许快明行因别飞外树物活部门无往船望新带队先力完却站代员机更九您每风级跟笑啊孩万少直意夜比阶连车重便斗马哪化太指变社似士者干石满日决百原拿群究各六本思解立河村八难早论吗根共让相研今其书坐接应关信觉步反处记将千找争领或师结块跑谁草越字加脚紧爱等习阵怕月青半火法题建赶位唱海七女任件感准张团屋离色脸片科倒睛利世刚且由送切星导晚表够整认响雪流未场该并底深刻平伟忙提确近亮轻讲农古黑告界拉名呀土清阳照办史改历转画造嘴此治北必服雨穿内识验传业菜爬睡兴形量咱观苦体众通冲合破友度术饭公旁房极南枪读沙岁线野坚空收算至政城劳落钱特围弟胜教热展包歌类渐强数乡呼性音答哥际旧神座章帮啦受系令跳非何牛取入岸敢掉忽种装顶急林停息句区衣般报叶压慢叔背细";

    private readonly string _waterMark;
    private readonly ICaptchaStore _store;

    private CaptchaEngine(CaptchaType type, string waterMark, ICaptchaStore store, CaptchaAssets assets)
    {
        Type = type;
        _waterMark = waterMark;
        _store = store;
        Assets = assets;
    }

    /// <summary>
    /// 本部署启用的类型。
    /// </summary>
    public CaptchaType Type { get; }

    internal CaptchaAssets Assets { get; }

    /// <summary>
    /// 加载内置素材。水印含字体缺失的字形时通过 missingGlyphs 返回，供调用方告警。
    /// </summary>
    public static CaptchaEngine Create(CaptchaType type, string waterMark, ICaptchaStore store, out IReadOnlyList<char> missingGlyphs)
    {
        CaptchaAssets assets = CaptchaAssets.Get();
        missingGlyphs = CaptchaDrawing.MissingGlyphs(assets.CjkTypeface, waterMark);
        return new CaptchaEngine(type, waterMark, store, assets);
    }

    private static string NewToken() => Guid.NewGuid().ToString("N");

    /// <summary>
    /// 生成挑战并写入一级键。
    /// </summary>
    public async Task<(CaptchaGenerated? Generated, CaptchaRepError? Error)> GetAsync(CancellationToken ct)
    {
        (CaptchaGenerated? generated, string value, CaptchaRepError? rep) = Type switch
        {
            CaptchaType.BlockPuzzle => BlockPuzzle(),
            CaptchaType.ClickWord => ClickWord(),
            CaptchaType.PictureWord => PictureWord(),
            _ => throw new InvalidOperationException($"未知的验证码类型 {Type}"),
        };
        if (rep is not null || generated is null)
        {
            return (null, rep);
        }
        await _store.SetAsync(KeyPrefix + generated.Token, value, Expires, ct).ConfigureAwait(false);
        return (generated, null);
    }

    /// <summary>
    /// 滑块拼图：x ∈ [200, W-w)，y 固定 5（模板与底图同高）。干扰项 interference-options 基线为 0，不绘制。
    /// </summary>
    private (CaptchaGenerated?, string, CaptchaRepError?) BlockPuzzle()
    {
        using SKBitmap original = CaptchaDrawing.Pick(Assets.Originals);
        CaptchaDrawing.DrawWaterMark(original, Assets.CjkTypeface, _waterMark, HanZiSizeHalf);
        SKBitmap template = Assets.Blocks[CaptchaCodec.RandomInt(Assets.Blocks.Count)];
        int width = original.Width;
        int height = original.Height;
        int x = 5;
        if (width - template.Width > 0)
        {
            int span = width - template.Width - 200;
            if (span <= 0)
            {
                return (null, string.Empty, CaptchaRepError.Failed());
            }
            x = CaptchaCodec.RandomInt(span) + 200;
        }
        int y = 5;
        if (height - template.Height > 0)
        {
            y = CaptchaCodec.RandomInt(height - template.Height) + 5;
        }
        using var jigsaw = new SKBitmap(new SKImageInfo(template.Width, template.Height, SKColorType.Rgba8888, SKAlphaType.Unpremul));
        jigsaw.Erase(SKColors.Transparent);
        CaptchaDrawing.CutByTemplate(original, template, jigsaw, x);
        string secretKey = CaptchaCodec.GenerateKey();
        var generated = new CaptchaGenerated
        {
            OriginalImageBase64 = CaptchaDrawing.JpgBase64(original),
            JigsawImageBase64 = CaptchaDrawing.PngBase64(jigsaw),
            Token = NewToken(),
            SecretKey = secretKey,
        };
        return (generated, new CaptchaPoint(secretKey, x, y).ToJson(), null);
    }

    /// <summary>
    /// 文字点选：4 个字按列分布，随机去掉前 3 个中的一个，其余 3 个按从左到右的顺序作为答案。
    /// </summary>
    private (CaptchaGenerated?, string, CaptchaRepError?) ClickWord()
    {
        using SKBitmap canvas = CaptchaDrawing.Pick(Assets.PicClicks);
        int width = canvas.Width;
        int height = canvas.Height;
        int skip = CaptchaCodec.RandomRange(1, WordCount) - 1;
        var picked = new List<char>(WordCount);
        while (picked.Count < WordCount)
        {
            char c = HanZi[CaptchaCodec.RandomInt(HanZi.Length)];
            if (!picked.Contains(c))
            {
                picked.Add(c);
            }
        }
        string secretKey = CaptchaCodec.GenerateKey();
        int average = width / (WordCount + 1);
        var words = new List<string>();
        var points = new List<string>();
        for (int i = 0; i < picked.Count; i++)
        {
            int x = i == 0
                ? CaptchaCodec.RandomRange(HanZiSizeHalf + 1, average - HanZiSizeHalf)
                : CaptchaCodec.RandomRange(average * i + HanZiSizeHalf, average * i + average - HanZiSizeHalf);
            int y = CaptchaCodec.RandomRange(HanZiSize, height - HanZiSize);
            byte[] rgb =
            [
                (byte)CaptchaCodec.RandomRange(1, 255),
                (byte)CaptchaCodec.RandomRange(1, 255),
                (byte)CaptchaCodec.RandomRange(1, 255),
            ];
            float angle = (float)(CaptchaCodec.RandomRange(-45, 45) * Math.PI / 180);
            CaptchaDrawing.DrawText(canvas, Assets.CjkTypeface, HanZiSize, picked[i].ToString(), x, y, angle, rgb);
            if (i != skip)
            {
                words.Add(picked[i].ToString());
                points.Add(new CaptchaPoint(secretKey, x, y).ToJson());
            }
        }
        CaptchaDrawing.DrawWaterMark(canvas, Assets.CjkTypeface, _waterMark, HanZiSizeHalf);
        var generated = new CaptchaGenerated
        {
            OriginalImageBase64 = CaptchaDrawing.PngBase64(canvas),
            WordList = words,
            Token = NewToken(),
            SecretKey = secretKey,
        };
        return (generated, "[" + string.Join(',', points) + "]", null);
    }

    /// <summary>
    /// 图片文字：4 位大写字母数字，120×40，干扰线与噪点（yudao PictureWordCaptchaServiceImpl）。
    /// </summary>
    private (CaptchaGenerated?, string, CaptchaRepError?) PictureWord()
    {
        const int width = 120;
        const int height = 40;
        char[] text = new char[4];
        for (int i = 0; i < text.Length; i++)
        {
            text[i] = PictureChars[CaptchaCodec.RandomInt(PictureChars.Length)];
        }
        static byte[] RandomColor(int min, int max) =>
            [(byte)CaptchaCodec.RandomRange(min, max), (byte)CaptchaCodec.RandomRange(min, max), (byte)CaptchaCodec.RandomRange(min, max)];

        using var canvas = new SKBitmap(new SKImageInfo(width, height, SKColorType.Rgba8888, SKAlphaType.Premul));
        byte[] background = RandomColor(200, 250);
        for (int y = 0; y < height; y++)
        {
            for (int x = 0; x < width; x++)
            {
                CaptchaDrawing.SetRgb(canvas, x, y, background);
            }
        }
        for (int i = 0; i < 10; i++)
        {
            CaptchaDrawing.DrawLine(
                canvas,
                CaptchaCodec.RandomInt(width),
                CaptchaCodec.RandomInt(height),
                CaptchaCodec.RandomInt(width),
                CaptchaCodec.RandomInt(height),
                RandomColor(100, 200));
        }
        for (int i = 0; i < text.Length; i++)
        {
            int x = 20 + 20 * i;
            int y = 24 + CaptchaCodec.RandomInt(8);
            float angle = (float)(CaptchaCodec.RandomRange(-45, 45) * Math.PI / 180);
            CaptchaDrawing.DrawText(canvas, Assets.LatinTypeface, 24, text[i].ToString(), x, y, angle, RandomColor(20, 130));
        }
        for (int i = 0; i < 100; i++)
        {
            CaptchaDrawing.SetRgb(canvas, CaptchaCodec.RandomInt(width), CaptchaCodec.RandomInt(height), RandomColor(0, 255));
        }
        string secretKey = CaptchaCodec.GenerateKey();
        var generated = new CaptchaGenerated
        {
            OriginalImageBase64 = CaptchaDrawing.PngBase64(canvas),
            Token = NewToken(),
            SecretKey = secretKey,
        };
        return (generated, new string(text) + "," + secretKey, null);
    }

    /// <summary>
    /// 本引擎生成的挑战 token：32 位小写十六进制。
    /// </summary>
    internal static bool IsGeneratedToken(string? token)
    {
        if (token is null || token.Length != 32)
        {
            return false;
        }
        foreach (char c in token)
        {
            if (c is not ((>= '0' and <= '9') or (>= 'a' and <= 'f')))
            {
                return false;
            }
        }
        return true;
    }

    /// <summary>
    /// 一次校验：原子取出一级挑战并判定，通过后写入二级票据。返回 null 为通过，否则是 AJ 的失败响应。
    /// Java 侧会落入 500 的情况（例如解密结果为空后 NPE、缓存格式损坏）与存储故障以异常抛出。
    /// 二级票据的键为 SecondKeyPrefix + AES(token---明文)，值为 token；前端提交的 captchaVerification 就是那段 AES 密文，
    /// 由 <see cref="VerificationAsync"/> 消费。
    /// </summary>
    public async Task<CaptchaRepError?> CheckAsync(string? token, string? pointJson, CancellationToken ct)
    {
        if (!IsGeneratedToken(token))
        {
            return CaptchaRepError.Invalid();
        }
        string? stored = await _store.TakeAsync(KeyPrefix + token, ct).ConfigureAwait(false);
        if (stored is null)
        {
            return CaptchaRepError.Invalid();
        }
        string plain;
        string secretKey;
        if (Type == CaptchaType.PictureWord)
        {
            int comma = stored.IndexOf(',', StringComparison.Ordinal);
            string code = comma < 0 ? stored : stored[..comma];
            secretKey = comma < 0 ? string.Empty : stored[(comma + 1)..];
            if (pointJson is null || !string.Equals(code, pointJson, StringComparison.OrdinalIgnoreCase))
            {
                return CaptchaRepError.Coordinate();
            }
            plain = pointJson;
        }
        else
        {
            List<CaptchaOptionalPoint> expected = ParseAnswer(stored);
            if (expected.Count == 0 || !expected[0].Ok)
            {
                throw new InvalidOperationException("验证码缓存格式不正确");
            }
            secretKey = expected[0].Point.SecretKey;
            string decrypted;
            try
            {
                if (!CaptchaCodec.TryDecrypt(pointJson ?? string.Empty, secretKey, out decrypted))
                {
                    throw new InvalidOperationException("验证码坐标为空");
                }
            }
            catch (CaptchaCryptoException e)
            {
                return CaptchaRepError.Error(e.Message);
            }
            List<CaptchaOptionalPoint> actual = ParseAnswer(decrypted);
            if (actual.Count != expected.Count)
            {
                return CaptchaRepError.Coordinate();
            }
            long tolerance = Type == CaptchaType.BlockPuzzle ? SlipOffset : HanZiSize;
            for (int i = 0; i < expected.Count; i++)
            {
                if (!expected[i].Ok)
                {
                    throw new InvalidOperationException("验证码缓存格式不正确");
                }
                if (!actual[i].Ok)
                {
                    throw new InvalidOperationException("验证码坐标格式不正确");
                }
                if (!PointMatches(Type, actual[i].Point, expected[i].Point, tolerance))
                {
                    return CaptchaRepError.Coordinate();
                }
            }
            plain = decrypted;
        }
        string value;
        try
        {
            value = CaptchaCodec.Encrypt(token + "---" + plain, secretKey);
        }
        catch (CaptchaCryptoException e)
        {
            return CaptchaRepError.Error(e.Message);
        }
        await _store.SetAsync(SecondKeyPrefix + value, token!, SecondExpires, ct).ConfigureAwait(false);
        return null;
    }

    private List<CaptchaOptionalPoint> ParseAnswer(string text)
    {
        if (Type == CaptchaType.BlockPuzzle)
        {
            bool ok = CaptchaCodec.TryParsePoint(text, out CaptchaPoint point);
            return [new CaptchaOptionalPoint(point, ok)];
        }
        return CaptchaCodec.ParsePoints(text);
    }

    /// <summary>
    /// 坐标在图片范围内，且与挑战的差值不超过容差（long 计算，不会溢出）。
    /// </summary>
    internal static bool PointMatches(CaptchaType type, CaptchaPoint actual, CaptchaPoint expected, long tolerance)
    {
        long x = actual.X;
        long y = actual.Y;
        long ex = expected.X;
        long ey = expected.Y;
        if (x < 0 || x > ImageWidth || y < 0 || y > ImageHeight)
        {
            return false;
        }
        if (type == CaptchaType.BlockPuzzle)
        {
            return Math.Abs(x - ex) <= tolerance && y == ey;
        }
        return Math.Abs(x - ex) <= tolerance && Math.Abs(y - ey) <= tolerance;
    }

    /// <summary>
    /// 二次校验（AbstractCaptchaService#verification）：二级票据存在即删除并通过。
    /// 用删除结果判断，并发重放时只有一个请求能通过（Java 是 EXISTS + DEL 两步）。不通过时 Message 为 repMsg，通过时为空串。
    /// </summary>
    public async Task<(string Message, bool Passed)> VerificationAsync(string captchaVerification, CancellationToken ct)
    {
        if (string.IsNullOrWhiteSpace(captchaVerification))
        {
            return ("captchaVerification不能为空", false);
        }
        bool deleted = await _store.DeleteAsync(SecondKeyPrefix + captchaVerification, ct).ConfigureAwait(false);
        return deleted ? (string.Empty, true) : (CaptchaInvalid, false);
    }
}
