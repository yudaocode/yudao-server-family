using System.Text.Json.Serialization;
using Yudao.Framework.Common.Pojo;
<%if Cs.HasBigDecimalQuery%>
using Yudao.Framework.Common.Util;
<%end%>
using Yudao.Framework.Common.Validation;
<%if Cs.HasJavaSchemaQuery%>
using Yudao.Framework.Web.Binding;
<%end%>

namespace <%Cs.Namespace%>;

public sealed class <%Cs.Class%>SaveReqVO
{
    /// <summary><%Cs.PkCommentXml%></summary>
    [JsonPropertyName(<%Cs.PkJsonLiteral%>)]
    public long? Id { get; set; }
<%for c in Cs.SaveColumns%>

    /// <summary><%c.CommentXml%></summary>
    [JsonPropertyName(<%c.JsonLiteral%>)]
<%if c.Validation != ""%>
    <%c.Validation%>
<%end%>
    public <%c.SaveType%> <%c.Property%> { get; set; }
<%end%>
}

public sealed class <%Cs.Class%>PageReqVO : PageParam
{
<%for c in Cs.PageColumns%>
<%if !for.first%>

<%end%>
    /// <summary><%c.CommentXml%></summary>
    [JsonPropertyName(<%c.JsonLiteral%>)]
<%if c.QueryAttribute != ""%>
    <%c.QueryAttribute%>
<%end%>
    public <%c.QueryType%> <%c.Property%> { get; set; }
<%end%>
}

public sealed class <%Cs.Class%>RespVO
{
<%for c in Cs.RespColumns%>
    /// <summary><%c.CommentXml%></summary>
    [JsonPropertyName(<%c.JsonLiteral%>)]
    public <%c.RespType%> <%c.Property%> { get; init; }

<%end%>
    internal static <%Cs.Class%>RespVO Of(<%Cs.Class%>DO row) => new()
    {
<%for c in Cs.RespColumns%>
        <%c.Property%> = <%c.RespValue%>,
<%end%>
    };
}
