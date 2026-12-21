using System.Text.Json.Serialization;
<%if !IsTree%>
using Yudao.Framework.Common.Pojo;
<%end%>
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
<%if Cs.WritesSubs%>
<%for s in Cs.Subs%>

    /// <summary><%s.CommentXml%></summary>
    [JsonPropertyName(<%s.JsonLiteral%>)]
    public <%s.SaveType%> <%s.Property%> { get; set; }
<%end%>
<%end%>
}

<%if IsTree%>
public sealed class <%Cs.Class%>ListReqVO
<%else%>
public sealed class <%Cs.Class%>PageReqVO : PageParam
<%end%>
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
<%for s in Cs.Subs%>

public sealed class <%s.Cs.Class%>SaveReqVO
{
    [JsonPropertyName(<%s.Cs.PkJsonLiteral%>)]
    public long? Id { get; set; }
<%for c in s.Cs.SaveColumns%>

    /// <summary><%c.CommentXml%></summary>
    [JsonPropertyName(<%c.JsonLiteral%>)]
    public <%c.SaveType%> <%c.Property%> { get; set; }
<%end%>
}

public sealed class <%s.Cs.Class%>RespVO
{
<%for c in s.Cs.RespColumns%>
    /// <summary><%c.CommentXml%></summary>
    [JsonPropertyName(<%c.JsonLiteral%>)]
    public <%c.RespType%> <%c.Property%> { get; init; }

<%end%>
    internal static <%s.Cs.Class%>RespVO Of(<%s.Cs.Class%>DO row) => new()
    {
<%for c in s.Cs.RespColumns%>
        <%c.Property%> = <%c.RespValue%>,
<%end%>
    };
}
<%end%>
