namespace Yudao.Framework.Push;

/// <summary>
/// WebSocket 与 SSE 共用的编号。
/// </summary>
internal static class PushIds
{
    /// <summary>hutool IdUtil#fastSimpleUUID：随机 UUID（版本 4）去掉连字符的 32 位十六进制。</summary>
    public static string NewEventId() => Guid.NewGuid().ToString("N");
}
