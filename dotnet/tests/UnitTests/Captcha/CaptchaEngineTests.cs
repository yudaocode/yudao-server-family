using System.Globalization;
using SkiaSharp;
using Xunit;
using Yudao.Framework.Captcha;

namespace Yudao.UnitTests.Captcha;

public class CaptchaEngineTests
{
    private const string TestToken = "0123456789abcdef0123456789abcdef";

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    private static (CaptchaEngine Engine, MemoryCaptchaStore Store) NewEngine(CaptchaType type)
    {
        var store = new MemoryCaptchaStore();
        CaptchaEngine engine = CaptchaEngine.Create(type, "芋道源码", store, out IReadOnlyList<char> missing);
        Assert.True(missing.Count == 0, "内置字体缺少水印字形 " + new string([.. missing]));
        return (engine, store);
    }

    private static string PutBlock(MemoryCaptchaStore store)
    {
        string key = CaptchaCodec.GenerateKey();
        store.Put(CaptchaEngine.KeyPrefix + TestToken, new CaptchaPoint(key, 230, 5).ToJson());
        return key;
    }

    private static string Answer(string key, string x, string y) =>
        CaptchaCodec.Encrypt(string.Create(CultureInfo.InvariantCulture, $$"""{"x":{{x}},"y":{{y}}}"""), key);

    private static SKBitmap Decode(string base64)
    {
        byte[] bytes = Convert.FromBase64String(base64);
        return SKBitmap.Decode(bytes) ?? throw new InvalidOperationException("图片无法解码");
    }

    [Fact]
    public async Task BlockPuzzleGenerateRangeAndAssets()
    {
        (CaptchaEngine engine, MemoryCaptchaStore store) = NewEngine(CaptchaType.BlockPuzzle);
        Assert.Equal(CaptchaType.BlockPuzzle, engine.Type);
        for (int i = 0; i < 10; i++)
        {
            (CaptchaGenerated? generated, CaptchaRepError? rep) = await engine.GetAsync(Ct);
            Assert.Null(rep);
            Assert.NotNull(generated);
            string stored = store.Peek(CaptchaEngine.KeyPrefix + generated.Token)!;
            Assert.True(CaptchaCodec.TryParsePoint(stored, out CaptchaPoint p));
            Assert.InRange(p.X, 200, 262);
            Assert.Equal(5, p.Y);
            Assert.Equal(generated.SecretKey, p.SecretKey);
            Assert.True(CaptchaEngine.IsGeneratedToken(generated.Token));
            Assert.NotNull(generated.JigsawImageBase64);
            Assert.Null(generated.WordList);
        }
        foreach (SKBitmap image in engine.Assets.Originals)
        {
            Assert.Equal((310, 155), (image.Width, image.Height));
        }
        foreach (SKBitmap image in engine.Assets.Blocks)
        {
            Assert.Equal((47, 155), (image.Width, image.Height));
        }
        Assert.Equal(53, CaptchaDrawing.WaterMarkWidth("芋道源码", 12));
    }

    [Fact]
    public async Task EveryModeProducesImagesOfExpectedFormat()
    {
        (CaptchaEngine puzzle, _) = NewEngine(CaptchaType.BlockPuzzle);
        (CaptchaGenerated? p, _) = await puzzle.GetAsync(Ct);
        byte[] jpg = Convert.FromBase64String(p!.OriginalImageBase64);
        Assert.Equal([0xFF, 0xD8], jpg[..2]);
        using (SKBitmap original = Decode(p.OriginalImageBase64))
        {
            Assert.Equal((310, 155), (original.Width, original.Height));
        }
        byte[] png = Convert.FromBase64String(p.JigsawImageBase64!);
        Assert.Equal([0x89, 0x50, 0x4E, 0x47], png[..4]);
        using (SKBitmap jigsaw = Decode(p.JigsawImageBase64!))
        {
            Assert.Equal((47, 155), (jigsaw.Width, jigsaw.Height));
            Assert.Contains(jigsaw.Pixels, pixel => pixel.Alpha > 200);
        }

        (CaptchaEngine click, _) = NewEngine(CaptchaType.ClickWord);
        (CaptchaGenerated? c, _) = await click.GetAsync(Ct);
        Assert.Equal([0x89, 0x50, 0x4E, 0x47], Convert.FromBase64String(c!.OriginalImageBase64)[..4]);
        using (SKBitmap clickImage = Decode(c.OriginalImageBase64))
        {
            Assert.Equal((310, 155), (clickImage.Width, clickImage.Height));
        }

        (CaptchaEngine word, _) = NewEngine(CaptchaType.PictureWord);
        (CaptchaGenerated? w, _) = await word.GetAsync(Ct);
        Assert.Equal([0x89, 0x50, 0x4E, 0x47], Convert.FromBase64String(w!.OriginalImageBase64)[..4]);
        using (SKBitmap wordImage = Decode(w.OriginalImageBase64))
        {
            Assert.Equal((120, 40), (wordImage.Width, wordImage.Height));
        }
        Assert.Null(w.JigsawImageBase64);
        Assert.Null(w.WordList);
    }

    [Fact]
    public async Task BlockPuzzleRejectsOverflowAndOutOfRange()
    {
        (CaptchaEngine engine, MemoryCaptchaStore store) = NewEngine(CaptchaType.BlockPuzzle);
        (string X, string Y)[] cases =
        [
            ("-2147483648", "5"), ("2147483878", "5"), ("1e300", "5"), ("-1e300", "5"),
            ("230", "-2147483648"), ("311", "5"), ("230", "156"), ("NaN", "5"), ("236", "5"), ("230", "6"),
        ];
        foreach ((string x, string y) in cases)
        {
            string key = PutBlock(store);
            CaptchaRepError? rep = await engine.CheckAsync(TestToken, Answer(key, x, y), Ct);
            Assert.True(rep is { RepCode: "6111" }, $"{x},{y}: {rep?.RepCode}");
            Assert.Equal(0, store.Count);
        }
    }

    [Fact]
    public async Task BlockPuzzlePassesOnceAndTicketIsSingleUse()
    {
        (CaptchaEngine engine, MemoryCaptchaStore store) = NewEngine(CaptchaType.BlockPuzzle);
        string key = PutBlock(store);
        string pointJson = Answer(key, "234.9", "5");
        Assert.Null(await engine.CheckAsync(TestToken, pointJson, Ct));
        CaptchaRepError? second = await engine.CheckAsync(TestToken, pointJson, Ct);
        Assert.Equal("6110", second?.RepCode);

        string ticket = CaptchaCodec.Encrypt(TestToken + """---{"x":234.9,"y":5}""", key);
        Assert.Equal(TestToken, store.Peek(CaptchaEngine.SecondKeyPrefix + ticket));
        Assert.True((await engine.VerificationAsync(ticket, Ct)).Passed);
        (string message, bool passed) = await engine.VerificationAsync(ticket, Ct);
        Assert.False(passed);
        Assert.Equal(CaptchaEngine.CaptchaInvalid, message);
        // Java 用 StringUtils.isEmpty 判断：空白串照常查票据，按失效处理
        Assert.Equal(("captchaVerification不能为空", false), await engine.VerificationAsync("", Ct));
        Assert.Equal((CaptchaEngine.CaptchaInvalid, false), await engine.VerificationAsync("  ", Ct));
    }

    [Fact]
    public async Task GeneratedChallengeRoundTripsThroughCheckAndVerification()
    {
        (CaptchaEngine engine, MemoryCaptchaStore store) = NewEngine(CaptchaType.BlockPuzzle);
        (CaptchaGenerated? generated, _) = await engine.GetAsync(Ct);
        string stored = store.Peek(CaptchaEngine.KeyPrefix + generated!.Token)!;
        Assert.True(CaptchaCodec.TryParsePoint(stored, out CaptchaPoint expected));
        string pointJson = CaptchaCodec.Encrypt(
            string.Create(CultureInfo.InvariantCulture, $$"""{"x":{{expected.X + 3}},"y":{{expected.Y}}}"""), generated.SecretKey);
        Assert.Null(await engine.CheckAsync(generated.Token, pointJson, Ct));
        List<string> tickets = store.KeysWithPrefix(CaptchaEngine.SecondKeyPrefix);
        Assert.Single(tickets);
        string verification = tickets[0][CaptchaEngine.SecondKeyPrefix.Length..];
        Assert.True(CaptchaCodec.TryDecrypt(verification, generated.SecretKey, out string plain));
        Assert.StartsWith(generated.Token + "---", plain, StringComparison.Ordinal);
        Assert.True((await engine.VerificationAsync(verification, Ct)).Passed);
    }

    [Fact]
    public async Task ConcurrentChecksIssueOneTicket()
    {
        (CaptchaEngine engine, MemoryCaptchaStore store) = NewEngine(CaptchaType.BlockPuzzle);
        string key = PutBlock(store);
        // 所有答案都在容差内，拿到挑战的那个请求必然通过
        var tasks = new List<Task<CaptchaRepError?>>();
        for (int x = 226; x <= 234; x++)
        {
            string answer = Answer(key, x.ToString(CultureInfo.InvariantCulture), "5");
            tasks.Add(Task.Run(() => engine.CheckAsync(TestToken, answer, Ct), Ct));
        }
        CaptchaRepError?[] results = await Task.WhenAll(tasks);
        Assert.Equal(1, results.Count(r => r is null));
        Assert.Single(store.KeysWithPrefix(CaptchaEngine.SecondKeyPrefix));
    }

    [Fact]
    public async Task ConcurrentVerificationPassesOnce()
    {
        (CaptchaEngine engine, MemoryCaptchaStore store) = NewEngine(CaptchaType.BlockPuzzle);
        store.Put(CaptchaEngine.SecondKeyPrefix + "ticket", TestToken);
        var tasks = Enumerable.Range(0, 8)
            .Select(_ => Task.Run(() => engine.VerificationAsync("ticket", Ct), Ct))
            .ToList();
        (string Message, bool Passed)[] results = await Task.WhenAll(tasks);
        Assert.Equal(1, results.Count(r => r.Passed));
    }

    [Fact]
    public async Task CheckTokenCannotReachSecondLevelKeys()
    {
        (CaptchaEngine engine, MemoryCaptchaStore store) = NewEngine(CaptchaType.BlockPuzzle);
        string ticketKey = CaptchaEngine.SecondKeyPrefix + "abc";
        store.Put(ticketKey, TestToken);
        foreach (string? token in new string?[] { "second-abc", string.Empty, "null", null, "0123456789ABCDEF0123456789ABCDEF", "../x" })
        {
            CaptchaRepError? rep = await engine.CheckAsync(token, "x", Ct);
            Assert.True(rep is { RepCode: "6110" }, $"token {token}: {rep?.RepCode}");
        }
        Assert.NotNull(store.Peek(ticketKey));
    }

    [Fact]
    public async Task ExpiredOrMissingChallengeIsInvalid()
    {
        (CaptchaEngine engine, _) = NewEngine(CaptchaType.BlockPuzzle);
        CaptchaRepError? rep = await engine.CheckAsync(TestToken, "x", Ct);
        Assert.Equal("6110", rep?.RepCode);
        Assert.Equal(CaptchaEngine.CaptchaInvalid, rep?.RepMsg);
    }

    [Fact]
    public async Task EmptyOrMalformedAnswerBehavesLikeJava()
    {
        (CaptchaEngine engine, MemoryCaptchaStore store) = NewEngine(CaptchaType.BlockPuzzle);
        // 密文为空：Java 解密得到 null 后 NPE，落入 500，这里抛异常
        PutBlock(store);
        await Assert.ThrowsAsync<InvalidOperationException>(() => engine.CheckAsync(TestToken, null, Ct));
        // 非法 Base64：repCode 0001，文案为解密错误
        string key = PutBlock(store);
        CaptchaRepError? rep = await engine.CheckAsync(TestToken, "!!!", Ct);
        Assert.Equal("0001", rep?.RepCode);
        Assert.StartsWith("Illegal base64 character", rep!.RepMsg, StringComparison.Ordinal);
        // 坐标格式不对：解析失败
        store.Put(CaptchaEngine.KeyPrefix + TestToken, new CaptchaPoint(key, 230, 5).ToJson());
        await Assert.ThrowsAsync<InvalidOperationException>(
            () => engine.CheckAsync(TestToken, CaptchaCodec.Encrypt("""{"x":"a"}""", key), Ct));
    }

    /// <summary>
    /// 点数同 AJ：按挑战的 3 个点依次比较，多交的点忽略（票据仍用提交的完整明文），先遇到错点为 6111，前面都对但少交按系统异常。
    /// 通过与否挑战都已作废，没有通过时不写票据。
    /// </summary>
    [Theory]
    [InlineData("""[{"x":22,"y":31},{"x":79,"y":45},{"x":150,"y":60}]""", "")]
    [InlineData("""[{"x":20,"y":30},{"x":80,"y":40},{"x":150,"y":60},{"x":1,"y":1}]""", "")]
    [InlineData("""[{"x":20,"y":30},{"x":80,"y":40},{"x":150,"y":60},{"x":"a"}]""", "")]
    [InlineData("""[{"x":20,"y":30},{"x":80,"y":40}]""", "500")]
    [InlineData("""[{"x":20,"y":30}]""", "500")]
    [InlineData("[]", "500")]
    [InlineData("""[{"x":20,"y":30},{"x":80,"y":40},{"x":150,"y":86}]""", "6111")]
    [InlineData("""[{"x":20,"y":56}]""", "6111")]
    [InlineData("""[{"x":20,"y":30},{"x":80,"y":66}]""", "6111")]
    [InlineData("""[{"x":20,"y":56},{"x":20,"y":30},{"x":80,"y":40},{"x":150,"y":60}]""", "6111")]
    public async Task ClickWordPointCount(string answer, string want)
    {
        (CaptchaEngine engine, MemoryCaptchaStore store) = NewEngine(CaptchaType.ClickWord);
        string key = CaptchaCodec.GenerateKey();
        store.Put(CaptchaEngine.KeyPrefix + TestToken,
            "[" + string.Join(',', new[] { (20, 30), (80, 40), (150, 60) }.Select(p => new CaptchaPoint(key, p.Item1, p.Item2).ToJson())) + "]");
        string pointJson = CaptchaCodec.Encrypt(answer, key);
        if (want == "500")
        {
            await Assert.ThrowsAsync<InvalidOperationException>(() => engine.CheckAsync(TestToken, pointJson, Ct));
        }
        else
        {
            Assert.Equal(want, (await engine.CheckAsync(TestToken, pointJson, Ct))?.RepCode ?? "");
        }
        Assert.Equal("6110", (await engine.CheckAsync(TestToken, pointJson, Ct))?.RepCode);
        string ticket = CaptchaCodec.Encrypt(TestToken + "---" + answer, key);
        Assert.Equal(want.Length == 0, (await engine.VerificationAsync(ticket, Ct)).Passed);
        Assert.Equal(0, store.Count);
    }

    /// <summary>第一个字的 x 最小为 13，容差 25：落在图片左侧以外、仍在容差内的点 Java 判为通过，超出容差的不通过。</summary>
    [Theory]
    [InlineData(-5, true)]
    [InlineData(-6, false)]
    public async Task ClickWordToleranceReachesOutsideTheImage(int x, bool passed)
    {
        (CaptchaEngine engine, MemoryCaptchaStore store) = NewEngine(CaptchaType.ClickWord);
        string key = CaptchaCodec.GenerateKey();
        store.Put(CaptchaEngine.KeyPrefix + TestToken, "[" + new CaptchaPoint(key, 20, 30).ToJson() + "]");
        CaptchaRepError? rep = await engine.CheckAsync(TestToken, CaptchaCodec.Encrypt("[" + $$"""{"x":{{x}},"y":30}""" + "]", key), Ct);
        Assert.Equal(passed ? null : "6111", rep?.RepCode);
    }

    /// <summary>容差含边界：滑块 x 差 5 以内且 y 相等，点选 x、y 都差 25 以内。</summary>
    [Theory]
    [InlineData(CaptchaType.BlockPuzzle, 95, 80, true)]
    [InlineData(CaptchaType.BlockPuzzle, 94, 80, false)]
    [InlineData(CaptchaType.BlockPuzzle, 105, 80, true)]
    [InlineData(CaptchaType.BlockPuzzle, 106, 80, false)]
    [InlineData(CaptchaType.BlockPuzzle, 100, 79, false)]
    [InlineData(CaptchaType.ClickWord, 75, 105, true)]
    [InlineData(CaptchaType.ClickWord, 74, 80, false)]
    [InlineData(CaptchaType.ClickWord, 125, 55, true)]
    [InlineData(CaptchaType.ClickWord, 126, 80, false)]
    [InlineData(CaptchaType.ClickWord, 100, 54, false)]
    [InlineData(CaptchaType.ClickWord, 100, 106, false)]
    public async Task ToleranceIncludesTheBoundary(CaptchaType type, int x, int y, bool passed)
    {
        (CaptchaEngine engine, MemoryCaptchaStore store) = NewEngine(type);
        string key = CaptchaCodec.GenerateKey();
        string stored = new CaptchaPoint(key, 100, 80).ToJson();
        string answer = $$"""{"x":{{x}},"y":{{y}}}""";
        bool list = type == CaptchaType.ClickWord;
        store.Put(CaptchaEngine.KeyPrefix + TestToken, list ? "[" + stored + "]" : stored);
        CaptchaRepError? rep = await engine.CheckAsync(TestToken, CaptchaCodec.Encrypt(list ? "[" + answer + "]" : answer, key), Ct);
        Assert.Equal(passed ? null : "6111", rep?.RepCode);
    }

    [Fact]
    public async Task ClickWordGenerate()
    {
        (CaptchaEngine engine, MemoryCaptchaStore store) = NewEngine(CaptchaType.ClickWord);
        (CaptchaGenerated? generated, CaptchaRepError? rep) = await engine.GetAsync(Ct);
        Assert.Null(rep);
        Assert.NotNull(generated);
        Assert.Equal(3, generated.WordList!.Count);
        Assert.Null(generated.JigsawImageBase64);
        List<CaptchaOptionalPoint> points = CaptchaCodec.ParsePoints(store.Peek(CaptchaEngine.KeyPrefix + generated.Token)!);
        Assert.Equal(3, points.Count);
        for (int i = 1; i < points.Count; i++)
        {
            Assert.True(points[i].Point.X > points[i - 1].Point.X, "答案应从左到右排列");
        }
    }

    [Fact]
    public async Task PictureWordCaseInsensitiveAndSingleUse()
    {
        (CaptchaEngine engine, MemoryCaptchaStore store) = NewEngine(CaptchaType.PictureWord);
        (CaptchaGenerated? generated, CaptchaRepError? rep) = await engine.GetAsync(Ct);
        Assert.Null(rep);
        string stored = store.Peek(CaptchaEngine.KeyPrefix + generated!.Token)!;
        string[] parts = stored.Split(',');
        Assert.Equal(4, parts[0].Length);
        Assert.Equal(generated.SecretKey, parts[1]);

        Assert.Equal("6111", (await engine.CheckAsync(generated.Token, "0000", Ct))?.RepCode);
        Assert.Equal("6110", (await engine.CheckAsync(generated.Token, parts[0], Ct))?.RepCode);

        store.Put(CaptchaEngine.KeyPrefix + TestToken, "AB2C," + parts[1]);
        Assert.Null(await engine.CheckAsync(TestToken, "ab2c", Ct));
        string ticket = CaptchaCodec.Encrypt(TestToken + "---ab2c", parts[1]);
        Assert.True((await engine.VerificationAsync(ticket, Ct)).Passed);
        Assert.False((await engine.VerificationAsync(ticket, Ct)).Passed);

        foreach (string? answer in new[] { null, "ab2c ", "" })
        {
            store.Put(CaptchaEngine.KeyPrefix + TestToken, "AB2C," + parts[1]);
            Assert.Equal("6111", (await engine.CheckAsync(TestToken, answer, Ct))?.RepCode);
        }
    }

    [Fact]
    public void BlankRepError()
    {
        CaptchaRepError rep = CaptchaRepError.Blank("captchaType");
        Assert.Equal("0011", rep.RepCode);
        Assert.Equal("captchaType不能为空", rep.RepMsg);
    }

    [Fact]
    public void EmbeddedFontsCoverCaptchaCharacters()
    {
        (CaptchaEngine engine, _) = NewEngine(CaptchaType.ClickWord);
        Assert.Empty(CaptchaDrawing.MissingGlyphs(engine.Assets.CjkTypeface, CaptchaEngine.HanZi));
        Assert.Empty(CaptchaDrawing.MissingGlyphs(engine.Assets.LatinTypeface, CaptchaEngine.PictureChars));
    }

    [Fact]
    public void MissingWaterMarkGlyphsAreReported()
    {
        CaptchaEngine.Create(CaptchaType.BlockPuzzle, "芋道😀", new MemoryCaptchaStore(), out IReadOnlyList<char> missing);
        Assert.NotEmpty(missing);
    }
}
