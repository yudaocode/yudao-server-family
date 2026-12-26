using System.Text;

namespace Yudao.Framework.Web.Multipart;

/// <summary>
/// 按原始字节数各部件头的大小，同 Tomcat <c>MultipartStream#readHeaders</c>：从分隔行的下一行数到结尾的空行，含结尾的 <c>\r\n\r\n</c>；
/// 冒号后有没有空格、值两侧的空白、非 UTF-8 字节都照原样计。请求体每读到一段就交给 <see cref="Feed"/>，分段规则同 ASP.NET
/// <c>MultipartReader</c>：第一个分隔符是 <c>--boundary</c>（前面可以有前导内容），之后是 <c>\r\n--boundary</c>；分隔行读到 <c>\r\n</c>，
/// 去掉空白后是 <c>--</c> 时结束；部件头逐行读到空行。结果按部件顺序排队，<c>MultipartReader</c> 每返回一个部件取一个。
/// </summary>
internal sealed class PartHeaderMeter
{
    private enum State
    {
        Delimiter,
        BoundaryLine,
        Headers,
        Done,
    }

    private const int MaxBoundaryLine = 128;

    private readonly byte[] _first;
    private readonly byte[] _next;
    private readonly int[] _firstFallback;
    private readonly int[] _nextFallback;
    private readonly Queue<long> _sizes = new();
    private readonly List<byte> _line = [];
    private State _state = State.Delimiter;
    private bool _afterFirst;
    private int _matched;
    private long _size;
    private int _lineLength;
    private bool _cr;

    public PartHeaderMeter(string boundary)
    {
        _first = Encoding.UTF8.GetBytes("--" + boundary);
        _next = Encoding.UTF8.GetBytes("\r\n--" + boundary);
        _firstFallback = Fallback(_first);
        _nextFallback = Fallback(_next);
    }

    /// <summary>取下一个部件的部件头字节数。</summary>
    public long Take() =>
        _sizes.TryDequeue(out var size) ? size : throw new InvalidOperationException("部件头计数与 MultipartReader 的分段不一致");

    public void Feed(ReadOnlySpan<byte> data)
    {
        foreach (var b in data)
        {
            switch (_state)
            {
                case State.Delimiter:
                    MatchDelimiter(b);
                    break;
                case State.BoundaryLine:
                    ReadBoundaryLine(b);
                    break;
                case State.Headers:
                    CountHeader(b);
                    break;
                default:
                    return;
            }
        }
    }

    private void MatchDelimiter(byte b)
    {
        var (pattern, fallback) = _afterFirst ? (_next, _nextFallback) : (_first, _firstFallback);
        while (_matched > 0 && pattern[_matched] != b)
        {
            _matched = fallback[_matched - 1];
        }
        if (pattern[_matched] == b)
        {
            _matched++;
        }
        if (_matched == pattern.Length)
        {
            _matched = 0;
            _afterFirst = true;
            _line.Clear();
            _cr = false;
            _state = State.BoundaryLine;
        }
    }

    private void ReadBoundaryLine(byte b)
    {
        if (_cr && b == '\n')
        {
            // 只需判断去掉空白后是不是 --；MultipartReader 读分隔行最多 100 字节，更长的已经报错，不必全存
            var rest = Encoding.ASCII.GetString([.. _line]).Trim();
            _state = rest == "--" ? State.Done : State.Headers;
            _size = 0;
            _lineLength = 0;
            _cr = false;
            return;
        }
        _cr = b == '\r';
        if (_line.Count < MaxBoundaryLine)
        {
            _line.Add(b);
        }
    }

    private void CountHeader(byte b)
    {
        _size++;
        if (_cr)
        {
            _cr = false;
            if (b == '\n')
            {
                if (_lineLength == 0)
                {
                    _sizes.Enqueue(_size);
                    _state = State.Delimiter;
                }
                _lineLength = 0;
                return;
            }
            _lineLength++;
        }
        if (b == '\r')
        {
            _cr = true;
        }
        else
        {
            _lineLength++;
        }
    }

    /// <summary>KMP 的部分匹配表。</summary>
    private static int[] Fallback(byte[] pattern)
    {
        var table = new int[pattern.Length];
        for (int i = 1, k = 0; i < pattern.Length; i++)
        {
            while (k > 0 && pattern[i] != pattern[k])
            {
                k = table[k - 1];
            }
            if (pattern[i] == pattern[k])
            {
                k++;
            }
            table[i] = k;
        }
        return table;
    }
}
