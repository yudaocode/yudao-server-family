using Yudao.Framework.Common.Exceptions;

namespace <%Cs.Namespace%>;

/// <summary>
/// <%Cs.CommentXml%>的错误码。TODO 待办：请把下面的错误码移到本模块的 ErrorCodeConstants（对应 Java ErrorCodeConstants），并给「TODO 补充编号」设置错误码编号！！！
/// </summary>
internal static class <%Cs.Class%>ErrorCodes
{
    // ========== <%Cs.CommentXml%> TODO 补充编号 ==========
    public static readonly ErrorCode <%Cs.Class%>NotExists = new(1_000_000_000 /* TODO 补充编号 */, <%Cs.NotExistsMessageLiteral%>);
<%for error in Cs.TreeErrors%>
    public static readonly ErrorCode <%error.Key%> = new(1_000_000_000 /* TODO 补充编号 */, <%error.Value%>);
<%end%>
<%if Cs.HasErpSubs%>
<%for s in Cs.Subs%>
    public static readonly ErrorCode <%s.Cs.Class%>NotExists = new(1_000_000_000 /* TODO 补充编号 */, <%s.Cs.NotExistsMessageLiteral%>);
<%if !s.Many%>
    public static readonly ErrorCode <%s.Cs.Class%>Exists = new(1_000_000_000 /* TODO 补充编号 */, <%s.Cs.ExistsMessageLiteral%>);
<%end%>
<%end%>
<%end%>
}
