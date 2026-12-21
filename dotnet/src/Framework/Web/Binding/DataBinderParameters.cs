using Microsoft.AspNetCore.Http;

namespace Yudao.Framework.Web.Binding;

/// <summary>
/// 查询对象绑定（Spring <c>WebDataBinder</c>）读取请求参数的视图。<see cref="ServletParameters.GetAllAsync"/> 在 <c>name</c> 不存在时回退读
/// <c>name[]</c>，那是 <c>@RequestParam</c>（Spring 6.2 <c>RequestParamMethodArgumentResolver</c>）的行为；数据绑定器的顺序是
/// <c>checkFieldDefaults</c>（<c>!name</c>）→ <c>checkFieldMarkers</c>（<c>_name</c>）→ <c>adaptEmptyArrayIndices</c>（<c>name[]</c>），
/// 所以字段标记先于 <c>name[]</c> 生效：<c>_readStatus=&amp;readStatus[]=true</c> 得到 false，而不是 true。这里提供不带回退的读取。
/// </summary>
internal sealed class DataBinderParameters
{
    private readonly HttpContext _http;
    private readonly HashSet<string> _names;

    private DataBinderParameters(HttpContext http, HashSet<string> names)
    {
        _http = http;
        _names = names;
    }

    public HttpContext Http => _http;

    public static async Task<DataBinderParameters> CreateAsync(HttpContext http) =>
        new(http, new HashSet<string>(await ServletParameters.NamesAsync(http).ConfigureAwait(false), StringComparer.Ordinal));

    /// <summary>非空下标，例如 beginTime[0]。空括号由 WebDataBinder 适配为普通参数。</summary>
    public bool HasIndexed(string name)
    {
        var prefix = name + "[";
        return _names.Any(key => key.StartsWith(prefix, StringComparison.Ordinal) && key.IndexOf(']', prefix.Length) > prefix.Length);
    }

    /// <summary>参数 <paramref name="name"/> 的全部值（查询串在前、再接表单体）；没有该参数时为空，不回退读 <c>name[]</c>。</summary>
    public async Task<IReadOnlyList<string>> GetExactAsync(string name) =>
        _names.Contains(name) ? await ServletParameters.GetAllAsync(_http, name).ConfigureAwait(false) : [];
}
