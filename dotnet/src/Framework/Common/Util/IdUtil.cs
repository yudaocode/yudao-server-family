namespace Yudao.Framework.Common.Util;

/// <summary>
/// hutool IdUtil 的编号写法（WebSocket 与 SSE 的事件编号、SSE 连接编号共用）。
/// </summary>
internal static class IdUtil
{
    /// <summary>hutool IdUtil#fastSimpleUUID：随机 UUID（版本 4）去掉连字符的 32 位十六进制。</summary>
    public static string FastSimpleUuid() => Guid.NewGuid().ToString("N");
}
