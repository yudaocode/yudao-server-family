namespace Yudao.Framework.Web.Multipart;

/// <summary>
/// multipart 解析失败的固定分类。ASP.NET 与解析库的错误文本可能带请求头或正文的原文，不往外传、不进日志。
/// </summary>
public enum MultipartFailure
{
    /// <summary>解析成功。</summary>
    None,

    /// <summary>超出上限：整包、单个部件、部件数、部件头或文本字段合计（Spring 转成 MaxUploadSizeExceededException）。</summary>
    TooLarge,

    /// <summary>缺 boundary 或 Content-Type 参数不合法。</summary>
    MissingBoundary,

    /// <summary>请求体格式错误（含未正常结束）。</summary>
    Malformed,

    /// <summary>部件的 Content-Disposition 无法按 Spring ContentDisposition 解析。</summary>
    InvalidDisposition,
}

/// <summary>
/// 一次请求按 Servlet/Tomcat 语义解析出的 multipart 内容（只含合法的顶层表单部件，见 <see cref="ServletMultipart"/>）：没有
/// <c>filename</c> 参数的部件是参数（Tomcat getSubmittedFileName() == null），带 <c>filename</c> 的部件（包括 <c>filename=""</c>）是文件，
/// 内容留给上传类接口读取；请求结束时随响应释放，删除临时文件。解析失败时不含任何参数与文件。
/// </summary>
public sealed class MultipartForm : IDisposable
{
    private readonly Dictionary<string, List<string>> _values = new(StringComparer.Ordinal);
    private readonly List<string> _names = [];
    private readonly List<MultipartFile> _files = [];

    internal MultipartForm(MultipartFailure failure = MultipartFailure.None)
    {
        Failure = failure;
    }

    /// <summary>解析失败的分类；成功为 <see cref="MultipartFailure.None"/>。</summary>
    public MultipartFailure Failure { get; }

    /// <summary>参数名，按首次出现的顺序（Tomcat 参数表的顺序）。</summary>
    public IReadOnlyList<string> Names => _names;

    /// <summary>表单里全部的文件部件（Tomcat 认定的，含 Spring 取不到文件名的）。</summary>
    public IReadOnlyList<MultipartFile> Files => _files;

    /// <summary>参数的值，按出现顺序；不存在返回空列表。</summary>
    public IReadOnlyList<string> GetValues(string name) => _values.TryGetValue(name, out var list) ? list : [];

    /// <summary>
    /// StandardMultipartHttpServletRequest#getFile：取名为 <paramref name="field"/> 的第一个文件部件，只含 Spring 取得到文件名的部件
    /// （<see cref="MultipartFile.FileName"/> 不为 null）；没有时返回 null。
    /// </summary>
    public MultipartFile? GetFile(string field) =>
        _files.FirstOrDefault(file => file.FileName is not null && string.Equals(file.Field, field, StringComparison.Ordinal));

    /// <summary>
    /// StandardMultipartHttpServletRequest#getFiles：名为 <paramref name="field"/>、Spring 取得到文件名的文件部件个数。Spring 绑定请求参数时
    /// 这些文件优先于同名的文本参数。
    /// </summary>
    public int CountFiles(string field) =>
        _files.Count(file => file.FileName is not null && string.Equals(file.Field, field, StringComparison.Ordinal));

    internal void AddValue(string name, string value)
    {
        if (!_values.TryGetValue(name, out var list))
        {
            _names.Add(name);
            _values[name] = list = [];
        }
        list.Add(value);
    }

    internal MultipartFile AddFile(string field, string? fileName)
    {
        var file = new MultipartFile(field, fileName);
        _files.Add(file);
        return file;
    }

    /// <summary>删除临时文件。</summary>
    public void Dispose()
    {
        foreach (var file in _files)
        {
            file.Dispose();
        }
    }
}
