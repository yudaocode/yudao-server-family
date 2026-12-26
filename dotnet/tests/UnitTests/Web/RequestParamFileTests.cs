using System.Reflection;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Abstractions;
using Microsoft.AspNetCore.Mvc.ModelBinding;
using Microsoft.AspNetCore.Routing;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Web.Binding;

namespace Yudao.UnitTests.Web;

/// <summary>
/// <c>@RequestParam Boolean</c>（用户导入的 updateSupport）在 multipart 里传成文件：文件优先于同名文本，类型错误的文案同 Rust
/// <c>form_merges_query_and_text</c>。
/// </summary>
public class RequestParamFileTests
{
    private const string FileType = "org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile";

    private static readonly byte[] Text = MultipartBodies.Part("form-data; name=\"flag\"", "1");
    private static readonly byte[] File = MultipartBodies.Part("form-data; name=\"flag\"; filename=\"a\"", "0");

    private static void Target([RequestParam("flag", Required = false, DefaultValue = "false")] bool flag) => _ = flag;

    private static async Task<ModelBindingContext> BindAsync(params byte[][] parts)
    {
        var http = new DefaultHttpContext();
        http.Request.Method = "POST";
        http.Request.ContentType = "multipart/form-data; boundary=x";
        http.Request.Body = new MemoryStream(MultipartBodies.Build("x", parts));
        var parameter = typeof(RequestParamFileTests).GetMethod(nameof(Target), BindingFlags.NonPublic | BindingFlags.Static)!.GetParameters()[0];
        var context = DefaultModelBindingContext.CreateBindingContext(new ActionContext(http, new RouteData(), new ActionDescriptor()),
            new CompositeValueProvider(), new EmptyModelMetadataProvider().GetMetadataForParameter(parameter), bindingInfo: null, modelName: "flag");
        await new RequestParamBinder().BindModelAsync(context);
        return context;
    }

    [Fact]
    public async Task FileWinsOverTextAndIsTypeMismatch()
    {
        Assert.Equal(true, (await BindAsync(Text)).Result.Model);
        Assert.Equal($"请求参数类型错误:Method parameter 'flag': Failed to convert value of type '{FileType}' to required type 'java.lang.Boolean'; "
            + $"Cannot convert value of type '{FileType}' to required type 'java.lang.Boolean' for property 'flag': PropertyEditor "
            + $"[org.springframework.beans.propertyeditors.CustomBooleanEditor] returned inappropriate value of type '{FileType}'",
            Error(await BindAsync(Text, File)));
        Assert.Equal("请求参数类型错误:Method parameter 'flag': Failed to convert value of type 'java.util.ArrayList' to required type 'java.lang.Boolean'; "
            + "Failed to convert from type [java.util.ArrayList<?>] to type [@org.springframework.web.bind.annotation.RequestParam java.lang.Boolean] for value [[...]]",
            Error(await BindAsync(File, File)));
    }

    private static string Error(ModelBindingContext context)
    {
        Assert.False(context.Result.IsModelSet);
        var exception = Assert.IsType<ServiceException>(Assert.Single(context.ModelState["flag"]!.Errors).Exception);
        Assert.Equal(400, exception.Code);
        return exception.Message;
    }
}
