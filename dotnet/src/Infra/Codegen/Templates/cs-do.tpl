using SqlSugar;
using Yudao.Framework.Db;

namespace <%Cs.Namespace%>;

/// <summary>
/// <%Cs.CommentXml%>（<%Cs.TableNameXml%>），由代码生成器生成：继承 BaseDO 并按租户隔离。
/// </summary>
[SugarTable(<%Cs.TableLiteral%>)]
internal sealed class <%Cs.Class%>DO : TenantBaseDO
{
    /// <summary><%Cs.PkCommentXml%></summary>
    [SugarColumn(ColumnName = <%Cs.PkColumnLiteral%>, IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }
<%for c in Cs.ModelColumns%>

    /// <summary><%c.CommentXml%></summary>
    <%c.SugarColumn%>
    public <%c.DoType%> <%c.Property%> { get; set; }
<%end%>
}
<%for s in Cs.Subs%>

/// <summary>
/// 子表 <%s.Cs.CommentXml%>（<%s.Cs.TableNameXml%>），由代码生成器生成：继承 BaseDO 并按租户隔离。
/// </summary>
[SugarTable(<%s.Cs.TableLiteral%>)]
internal sealed class <%s.Cs.Class%>DO : TenantBaseDO
{
    /// <summary><%s.Cs.PkCommentXml%></summary>
    [SugarColumn(ColumnName = <%s.Cs.PkColumnLiteral%>, IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }
<%for c in s.Cs.ModelColumns%>

    /// <summary><%c.CommentXml%></summary>
    <%c.SugarColumn%>
    public <%c.DoType%> <%c.Property%> { get; set; }
<%end%>
}
<%end%>
