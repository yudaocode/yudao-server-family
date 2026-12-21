namespace Yudao.Framework.Common.Exceptions;

/// <summary>
/// 错误码，数值与文案与 Java ErrorCode 一致。
/// </summary>
public sealed record ErrorCode(int Code, string Msg);

/// <summary>
/// 全局错误码，取值见 Java GlobalErrorCodeConstants，只列出已用到的项。
/// </summary>
public static class GlobalErrorCodes
{
    public static readonly ErrorCode BadRequest = new(400, "请求参数不正确");
    public static readonly ErrorCode Unauthorized = new(401, "账号未登录");
    public static readonly ErrorCode Forbidden = new(403, "没有该操作权限");
    public static readonly ErrorCode NotFound = new(404, "请求未找到");
    public static readonly ErrorCode MethodNotAllowed = new(405, "请求方法不正确");
    public static readonly ErrorCode InternalServerError = new(500, "系统异常");
    public static readonly ErrorCode NotImplemented = new(501, "功能未实现/未开启");

    /// <summary>TOO_MANY_REQUESTS：限流拒绝（protection ratelimiter）。</summary>
    public static readonly ErrorCode TooManyRequests = new(429, "请求过于频繁，请稍后重试");

    /// <summary>REPEATED_REQUESTS：幂等拒绝（protection idempotent）。</summary>
    public static readonly ErrorCode RepeatedRequests = new(900, "重复请求，请稍后重试");
}
