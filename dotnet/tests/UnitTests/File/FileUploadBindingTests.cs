using System.Reflection;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Module.Infra.File;
using Yudao.UnitTests.Web;

namespace Yudao.UnitTests.Files;

/// <summary>
/// 上传接口的参数绑定，来源同公共 E2E <c>test_infra_file.test_file_sent_as_text</c>：FileUploadReqVO 按请求参数绑定，String 转不成
/// MultipartFile 时报类型错误；同时有文件部件时取文件，与先后无关。多个文本时来源类型是 <c>String[]</c>（TypeConverterDelegate 按原值的类型报告）。
/// </summary>
public class FileUploadBindingTests
{
    private static readonly byte[] TextPart = MultipartBodies.Part("form-data; name=\"file\"", "x");
    private static readonly byte[] FilePart = MultipartBodies.Part("form-data; name=\"file\"; filename=\"a.txt\"", "abc");
    private static readonly byte[] BadDirectory = MultipartBodies.Part("form-data; name=\"directory\"", "../x");

    /// <summary>Tomcat 认作文件、Spring 取不到文件名的部件：既不是文件也不是参数。</summary>
    private static readonly byte[] NoSpringName = MultipartBodies.Part("form-data; name=\"file\"; filename =\"a.txt\"", "abc");

    private static string Mismatch(string source) =>
        $"请求参数不正确:Failed to convert property value of type '{source}' to required type 'org.springframework.web.multipart.MultipartFile' "
        + $"for property 'file'; Cannot convert value of type '{source}' to required type 'org.springframework.web.multipart.MultipartFile' "
        + "for property 'file': no matching editors or conversion strategy found";

    /// <summary>成功时返回 Service 收到的文件名，参数错误时返回文案。</summary>
    private static async Task<string> UploadAsync(string query, params byte[][] parts)
    {
        var context = new DefaultHttpContext();
        var body = MultipartBodies.Build("x", parts);
        context.Request.Method = "POST";
        context.Request.QueryString = new QueryString(query);
        context.Request.ContentType = "multipart/form-data; boundary=x";
        context.Request.Body = new MemoryStream(body);
        context.Request.ContentLength = body.Length;
        var controller = new FileController(DispatchProxy.Create<IFileService, UploadedName>(), NullLogger<FileController>.Instance)
        {
            ControllerContext = new ControllerContext { HttpContext = context },
        };
        try
        {
            return (await controller.UploadFileAsync()).Data!;
        }
        catch (ServiceException exception)
        {
            Assert.Equal(400, exception.Code);
            return exception.Message;
        }
    }

    [Fact]
    public async Task TextInsteadOfFileIsTypeMismatch()
    {
        Assert.Equal(Mismatch("java.lang.String"), await UploadAsync("", TextPart));
        Assert.Equal(Mismatch("java.lang.String"), await UploadAsync("?file=x", BadDirectory));
        Assert.Equal(Mismatch("java.lang.String[]"), await UploadAsync("", TextPart, TextPart));
    }

    [Fact]
    public async Task FilePartWinsOverText()
    {
        Assert.Equal("a.txt", await UploadAsync("", TextPart, FilePart));
        Assert.Equal("a.txt", await UploadAsync("", FilePart, TextPart));
        Assert.Equal("请求参数不正确:文件目录不正确", await UploadAsync("", TextPart, FilePart, BadDirectory));
    }

    /// <summary>directory 传成文件时优先于同名文本，转不成 String；文案同 Rust 上传接口（对照过固定 Java）。</summary>
    [Fact]
    public async Task DirectorySentAsFileIsTypeMismatch()
    {
        const string file = "org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile";
        const string single = $"请求参数不正确:Failed to convert property value of type '{file}' to required type 'java.lang.String' for property 'directory'; "
            + $"Cannot convert value of type '{file}' to required type 'java.lang.String' for property 'directory': no matching editors or conversion strategy found";
        const string many = "请求参数不正确:Failed to convert property value of type 'java.util.ArrayList' to required type 'java.lang.String' for property 'directory'; "
            + "Failed to convert from type [java.util.ArrayList<?>] to type [@io.swagger.v3.oas.annotations.media.Schema java.lang.String] for value [[...]]";
        var directory = MultipartBodies.Part("form-data; name=\"directory\"; filename=\"d\"", "x");
        Assert.Equal(single, await UploadAsync("?directory=a", FilePart, directory));
        Assert.Equal(many, await UploadAsync("", FilePart, directory, directory));
        // Spring 取不到文件名的部件不是文件，也不是参数
        Assert.Equal("a.txt", await UploadAsync("", FilePart, MultipartBodies.Part("form-data; name=\"directory\"; filename =\"d\"", "../x")));
    }

    [Fact]
    public async Task MissingFileKeepsRequiredMessage()
    {
        Assert.Equal("请求参数不正确:文件附件不能为空", await UploadAsync("", BadDirectory));
        Assert.Equal("请求参数不正确:文件附件不能为空", await UploadAsync("", NoSpringName));
    }

    /// <summary>只实现 CreateFileAsync，返回收到的文件名。</summary>
    public class UploadedName : DispatchProxy
    {
        protected override object? Invoke(MethodInfo? targetMethod, object?[]? args) =>
            targetMethod!.Name == nameof(IFileService.CreateFileAsync)
                ? Task.FromResult(((FileUpload)args![1]!).Name!)
                : throw new NotSupportedException(targetMethod.Name);
    }
}
