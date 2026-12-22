using SqlSugar;
using Yudao.Framework.Common.Util;

namespace Yudao.Framework.Db;

/// <summary>
/// 代码生成 BigDecimal 字段的比较条件，对应 Java Mapper 的 eq/ne/gt/ge/lt/le 与 MyBatis 的 <c>setBigDecimal</c>：
/// <list type="bullet">
/// <item>值能原样放进 decimal 时按 decimal 参数（MySqlConnector 写成十进制字面量，Npgsql 发 numeric，与 Java 驱动相同）；</item>
/// <item>放不下时（超过 96 位整数或 28 位小数）PostgreSQL 以 <c>BigDecimal#toString</c> 文本参数 <c>CAST</c> 为 numeric（PgJDBC 42.7.11
/// 按二进制 numeric 发送；两者在 ±10^131071 与 16383 位小数以内结果相同，超出时同为数据库错误，见 dotnet/AGENTS.md 第 13 节）；MySQL 照
/// Connector/J 9.7.0 的客户端预处理把 <c>toPlainString</c> 写进 SQL（只含数字、小数点与负号，长度上限 <see cref="MaxPlainLength"/>）。</item>
/// </list>
/// SQL Server 放不下时同样写成十进制字面量，超过 38 位由数据库报错（decimal 的精度上限）。
/// MySQL 与 PostgreSQL 都按精确数值比较（Java 9be291b8 同驱动实跑，本地 <c>artifacts/r56/bigdecimal-jdbc-probe/</c>）。
/// </summary>
public static class BigDecimalConditions
{
    /// <summary>MySQL 写进 SQL 的 <c>toPlainString</c> 字符数上限，超过时按系统异常（Java 没有上限）。</summary>
    public const int MaxPlainLength = 1_000_000;

    private static readonly HashSet<string> Operators = ["=", "<>", "<", "<=", ">", ">="];

    /// <summary>
    /// <paramref name="value"/> 为 null 时不加条件；否则加 <c>列 运算符 值</c>。<paramref name="parameter"/> 是不带 @ 的参数名，
    /// 同一查询里唯一。
    /// </summary>
    public static ISugarQueryable<T> WhereBigDecimal<T>(this ISugarQueryable<T> query, ISqlSugarClient db, string column, string op,
        BigDecimal? value, string parameter)
    {
        if (!Operators.Contains(op))
        {
            throw new ArgumentException($"不支持的比较运算符 {op}", nameof(op));
        }
        if (value is not { } number)
        {
            return query;
        }
        var left = db.QuoteName(column) + " " + op + " ";
        var name = "@" + parameter;
        if (number.TryToDecimal(out var exact))
        {
            return query.Where(left + name, new List<SugarParameter> { new(name, exact) });
        }
        if (db.IsPostgreSql())
        {
            return query.Where(left + "CAST(" + name + " AS numeric)", new List<SugarParameter> { new(name, number.ToString()) });
        }
        return query.Where(left + number.ToPlainString(MaxPlainLength));
    }
}
