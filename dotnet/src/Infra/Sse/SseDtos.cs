using Yudao.Framework.Common.Validation;

namespace Yudao.Module.Infra.Sse;

public sealed class SseConfigRespVO
{
    public bool SseEnabled { get; init; }

    public string? SsePath { get; init; }

    public long? SseHeartbeatInterval { get; init; }

    public long? SseRetryInterval { get; init; }

    public bool WebsocketEnabled { get; init; }
}

public sealed class SseDemoSendReqVO
{
    public long? ToUserId { get; set; }

    [NotEmpty("消息内容不能为空")]
    [Size(0, 500, "消息内容不能超过 500 个字符")]
    public string? Text { get; set; }
}

/// <summary>演示消息内容（DemoReceiveMessage），字段顺序 fromUserId、text、single。</summary>
internal sealed class SseDemoReceiveMessage
{
    public long? FromUserId { get; init; }

    public string? Text { get; init; }

    public bool? Single { get; init; }
}
