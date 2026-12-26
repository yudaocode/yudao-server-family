using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Http.Features;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.Logging;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Framework.Web.Multipart;

namespace Yudao.Module.Infra.File;

[ApiController]
[Tags("管理后台 - 文件存储")]
[Route("admin-api/infra/file")]
public sealed partial class FileController(IFileService fileService, ILogger<FileController> logger) : ControllerBase
{
    private const string MultipartFileType = "org.springframework.web.multipart.MultipartFile";

    /// <summary>
    /// FileController#uploadFile：FileUploadReqVO 按表单绑定（file 必填，directory 须是合法目录，多个值逗号连接）。multipart 里有多个
    /// file 部件时取第一个；没有文件部件、只有名为 file 的参数（文本字段或查询串）时是类型错误，directory 传成文件时同样是类型错误，
    /// 都先于必填与目录校验（顺序同 Rust）。上传是写入链，
    /// 不接收请求取消信号。
    /// </summary>
    [EndpointSummary("上传文件")]
    [HttpPost("upload")]
    public async Task<CommonResult<string>> UploadFileAsync()
    {
        // StandardMultipartHttpServletRequest#getFile：名为 file、Spring 取得到文件名的第一个文件部件（解析失败已由 SecurityGuard 报错）
        var form = await ServletMultipart.GetAsync(HttpContext);
        var file = form?.GetFile("file");
        var directories = await ServletParameters.GetAllAsync(HttpContext, "directory");
        var directoryFileCount = form?.CountFiles("directory") ?? 0;
        // Spring 按属性绑定：directory 同时有文本和文件部件时，先于 file 的文本类型错误报告 directory。
        if (directoryFileCount > 0 && directories.Count > 0)
        {
            throw ServiceException.InvalidParam(directoryFileCount == 1
                ? $"Failed to convert property value of type '{MultipartFile.SpringType}' to required type 'java.lang.String' for property 'directory'; "
                    + $"Cannot convert value of type '{MultipartFile.SpringType}' to required type 'java.lang.String' for property 'directory': "
                    + "no matching editors or conversion strategy found"
                : "Failed to convert property value of type 'java.util.ArrayList' to required type 'java.lang.String' for property 'directory'; "
                    + "Failed to convert from type [java.util.ArrayList<?>] to type [@io.swagger.v3.oas.annotations.media.Schema java.lang.String] for value [[...]]");
        }
        if (file is null && await ServletParameters.GetAllAsync(HttpContext, "file") is { Count: > 0 } texts)
        {
            var source = texts.Count > 1 ? "java.lang.String[]" : "java.lang.String";
            throw ServiceException.InvalidParam(
                $"Failed to convert property value of type '{source}' to required type '{MultipartFileType}' for property 'file'; "
                + $"Cannot convert value of type '{source}' to required type '{MultipartFileType}' for property 'file': "
                + "no matching editors or conversion strategy found");
        }
        // 同名文件部件优先于文本（WebDataBinder#bindMultipart），转不成 String
        if (form?.CountFiles("directory") is > 0 and var directoryFiles)
        {
            throw ServiceException.InvalidParam(directoryFiles == 1
                ? $"Failed to convert property value of type '{MultipartFile.SpringType}' to required type 'java.lang.String' for property 'directory'; "
                    + $"Cannot convert value of type '{MultipartFile.SpringType}' to required type 'java.lang.String' for property 'directory': "
                    + "no matching editors or conversion strategy found"
                : "Failed to convert property value of type 'java.util.ArrayList' to required type 'java.lang.String' for property 'directory'; "
                    + "Failed to convert from type [java.util.ArrayList<?>] to type [@io.swagger.v3.oas.annotations.media.Schema java.lang.String] for value [[...]]");
        }
        var directory = directories.Count == 0 ? null : string.Join(",", directories);
        if (file is null)
        {
            throw ServiceException.InvalidParam("文件附件不能为空");
        }
        if (!FilePaths.IsDirectoryValid(directory))
        {
            throw ServiceException.InvalidParam("文件目录不正确");
        }
        var content = file.OpenRead();
        await using (content)
        {
            return CommonResult.Success(await fileService.CreateFileAsync(HttpContext.GetLoginUserId(),
                new FileUpload(file.FileName!, file.Length, content), directory, CancellationToken.None));
        }
    }

    [EndpointSummary("获取文件预签名地址（上传）")]
    [HttpGet("presigned-url")]
    public async Task<CommonResult<FilePresignedUrlRespVO>> GetFilePresignedUrlAsync([RequestParam("name")] string name,
        [RequestParam("directory", Required = false)] string? directory) =>
        CommonResult.Success(await fileService.PresignPutUrlAsync(name, directory));

    [EndpointSummary("创建文件")]
    [HttpPost("create")]
    public async Task<CommonResult<long>> CreateFileAsync([FromBody] FileCreateReqVO createReqVO) =>
        CommonResult.Success(await fileService.CreateFileRecordAsync(HttpContext.GetLoginUserId(), createReqVO));

    [EndpointSummary("获得文件")]
    [HttpGet("get")]
    [PreAuthorize("infra:file:query")]
    public async Task<CommonResult<FileRespVO>> GetFileAsync([RequestParam("id")] long id) =>
        CommonResult.Success(await fileService.GetFileAsync(id));

    [EndpointSummary("删除文件")]
    [HttpDelete("delete")]
    [PreAuthorize("infra:file:delete")]
    public async Task<CommonResult<bool>> DeleteFileAsync([RequestParam("id")] long id)
    {
        await fileService.DeleteFileAsync(HttpContext.GetLoginUserId(), id, CancellationToken.None);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除文件")]
    [HttpDelete("delete-list")]
    [PreAuthorize("infra:file:delete")]
    public async Task<CommonResult<bool>> DeleteFileListAsync([RequestParam("ids")] LongList ids)
    {
        await fileService.DeleteFileListAsync(HttpContext.GetLoginUserId(), ids, CancellationToken.None);
        return CommonResult.Success(true);
    }

    /// <summary>
    /// FileController#getFileContent：免登录、忽略租户（@PermitAll、@TenantIgnore），另由 Infra SecurityConfiguration 按路径
    /// <c>/admin-api/infra/file/*/get/**</c> 放行、不限方法，匿名 HEAD 同样可下载。路径取原始请求 URI（不含查询串）里第一个
    /// <c>/get/</c> 之后的部分，按 HttpUtils#decodeUrlPath 解码（<c>+</c> 保持字面）；路径为空或解码失败按系统异常，路径不合法返回
    /// 「文件路径不正确」，文件不存在返回 HTTP 404、空响应体，否则按 FileTypeUtils#writeAttachment 流式输出。
    /// </summary>
    [EndpointSummary("下载文件")]
    [HttpGet("{configId}/get/{**path}")]
    [PermitAll]
    [PathPermitAll]
    [TenantIgnore]
    public async Task GetFileContentAsync([FromRoute(Name = "configId")] string configIdText)
    {
        if (!SpringConversion.TryConvertInteger(configIdText, 64, out var parsed, out var trimmed) || parsed is not { } configId)
        {
            throw SpringConversion.ParamMismatch("configId", "java.lang.String", "java.lang.Long", SpringConversion.NumberError(trimmed));
        }
        var requestUri = HttpContext.Features.Get<IHttpRequestFeature>()?.RawTarget;
        if (string.IsNullOrEmpty(requestUri))
        {
            // Kestrel 总是给出原始请求目标；TestServer 等宿主给空串，按已解码的路径重新编码（%2F 等会先被解码）
            requestUri = Request.PathBase.ToUriComponent() + Request.Path.ToUriComponent();
        }
        var question = requestUri.IndexOf('?', StringComparison.Ordinal);
        if (question >= 0)
        {
            requestUri = requestUri[..question];
        }
        var get = requestUri.IndexOf("/get/", StringComparison.Ordinal);
        var rawPath = get < 0 ? "" : requestUri[(get + "/get/".Length)..];
        if (rawPath.Length == 0)
        {
            throw new ArgumentException("结尾的 path 路径必须传递");
        }
        var path = FilePaths.DecodeUrlPath(rawPath);
        var download = await fileService.OpenFileAsync(configId, path, HttpContext.RequestAborted);
        if (download.Content is not { } content)
        {
            LogFileNotFound(logger, configId, path);
            Response.StatusCode = StatusCodes.Status404NotFound;
            return;
        }
        await using (content)
        {
            await FileAttachments.WriteAsync(Response, download.Filename, content, logger, HttpContext.RequestAborted);
        }
    }

    [EndpointSummary("获得文件分页")]
    [HttpGet("page")]
    [PreAuthorize("infra:file:query")]
    public async Task<CommonResult<PageResult<FileRespVO>>> GetFilePageAsync([FromQueryObject] FilePageReqVO pageVO) =>
        CommonResult.Success(await fileService.GetFilePageAsync(pageVO));

    [LoggerMessage(Level = LogLevel.Warning, Message = "文件不存在 configId={ConfigId} path={Path}")]
    private static partial void LogFileNotFound(ILogger logger, long configId, string path);
}
