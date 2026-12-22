using System.Text;
using System.Text.RegularExpressions;
using Yudao.Framework.Db;

namespace Yudao.IntegrationTests;

/// <summary>
/// 用例里按 MySQL 写的造数与核对 SQL 在 PostgreSQL 上的改写（规则同 e2e/dotnet/e2e_support.py 的 postgres_sql，只覆盖用例用到的写法）：
/// <list type="bullet">
/// <item>字符串外的 <c>b'0'</c> / <c>b'1'</c> 换成未定类型的 <c>'0'</c> / <c>'1'</c>：PostgreSQL 的 <c>deleted</c>（int2）与其余 <c>bit(1)</c> 列（bool）都接受；</item>
/// <item><c>NOW()</c> → <c>LOCALTIMESTAMP</c>，<c>CONNECTION_ID()</c> → <c>pg_backend_pid()</c>，<c>列 + 0</c> → <c>CAST(列 AS INTEGER)</c>；</item>
/// <item><c>IFNULL(a, b)</c> → <c>COALESCE</c>（b 是字符串字面量时 a 先转文本），<c>GROUP_CONCAT(x ORDER BY y)</c> → <c>string_agg</c>；</item>
/// <item>不带 <c>id</c> 列的 <c>INSERT INTO 表 (列…) VALUES (…)</c> 按 Java <c>@KeySequence</c> 补 <c>nextval('表_seq')</c>（MySQL 由自增列生成）。</item>
/// </list>
/// 参数（<c>@name</c>）原样保留；参数的类型由调用方给对（PostgreSQL 不把 text 隐式转成 bigint、timestamp）。
/// <para>
/// SQL Server 用同一套规则换成 T-SQL 的函数；含非 ASCII 字符的字面量加 <c>N</c> 前缀，带 <c>id</c> 列的 INSERT 前后开关 IDENTITY_INSERT。
/// </para>
/// </summary>
internal static partial class TestSql
{
    /// <summary>按方言返回可执行的 SQL：MySQL 原样，PostgreSQL、SQL Server 改写。</summary>
    public static string For(DbDialect dialect, string mysql) => dialect switch
    {
        DbDialect.PostgreSql => Postgres(mysql),
        DbDialect.SqlServer => SqlServer(mysql),
        _ => mysql,
    };

    public static string Postgres(string mysql)
    {
        var statements = SplitStatements(mysql).Select(statement =>
            AddSequenceId(RewriteCalls(RewriteTokens(statement, "LOCALTIMESTAMP", "pg_backend_pid()"), sqlServer: false)));
        return string.Join("; ", statements);
    }

    public static string SqlServer(string mysql)
    {
        var statements = SplitStatements(mysql).Select(statement =>
            AllowExplicitId(UnicodeLiterals(RewriteCalls(RewriteTokens(statement, "SYSDATETIME()", "@@SPID"), sqlServer: true))));
        return string.Join("; ", statements);
    }

    private static string UnicodeLiterals(string statement) =>
        StringLiteral().Replace(statement, match => match.Value.All(char.IsAscii) ? match.Value : "N" + match.Value);

    private static string AllowExplicitId(string statement)
    {
        var insert = InsertColumns().Match(statement);
        if (!insert.Success || !insert.Groups[2].Value.Split(',').Any(column => column.Trim().Equals("id", StringComparison.OrdinalIgnoreCase)))
        {
            return statement;
        }
        var table = insert.Groups[1].Value;
        return $"SET IDENTITY_INSERT {table} ON; {statement}; SET IDENTITY_INSERT {table} OFF";
    }

    private static List<string> SplitStatements(string sql)
    {
        var statements = new List<string>();
        var current = new StringBuilder();
        var inString = false;
        foreach (var c in sql)
        {
            if (c == '\'')
            {
                inString = !inString;
            }
            if (c == ';' && !inString)
            {
                statements.Add(current.ToString());
                current.Clear();
            }
            else
            {
                current.Append(c);
            }
        }
        statements.Add(current.ToString());
        return statements.Select(statement => statement.Trim()).Where(statement => statement.Length > 0).ToList();
    }

    private static string RewriteTokens(string statement, string now, string sessionId)
    {
        var output = new StringBuilder();
        var inString = false;
        for (var i = 0; i < statement.Length; i++)
        {
            var c = statement[i];
            if (inString)
            {
                output.Append(c);
                inString = c != '\'';
                continue;
            }
            if (c == 'b' && i + 3 < statement.Length && statement[i + 1] == '\'' && statement[i + 2] is '0' or '1' && statement[i + 3] == '\''
                && !(i > 0 && (char.IsLetterOrDigit(statement[i - 1]) || statement[i - 1] == '_')))
            {
                output.Append('\'').Append(statement[i + 2]).Append('\'');
                i += 3;
                continue;
            }
            inString = c == '\'';
            output.Append(c);
        }
        var text = output.ToString().Replace("NOW()", now, StringComparison.Ordinal)
            .Replace("CONNECTION_ID()", sessionId, StringComparison.Ordinal);
        return PlusZero().Replace(text, "CAST($1 AS INTEGER)");
    }

    private static string RewriteCalls(string text, bool sqlServer)
    {
        var output = new StringBuilder();
        var inString = false;
        var i = 0;
        while (i < text.Length)
        {
            var c = text[i];
            if (inString)
            {
                output.Append(c);
                inString = c != '\'';
                i++;
                continue;
            }
            if (c == '\'')
            {
                inString = true;
            }
            else if (!(i > 0 && (char.IsLetterOrDigit(text[i - 1]) || text[i - 1] is '_' or '.')))
            {
                string? name = text.AsSpan(i).StartsWith("IFNULL(") ? "IFNULL" : text.AsSpan(i).StartsWith("GROUP_CONCAT(") ? "GROUP_CONCAT" : null;
                if (name is not null)
                {
                    var (args, end) = CallArgs(text, i + name.Length);
                    args = args.Select(arg => RewriteCalls(arg, sqlServer)).ToList();
                    output.Append(name == "IFNULL" ? IfNull(args, sqlServer) : GroupConcat(args, sqlServer));
                    i = end;
                    continue;
                }
            }
            output.Append(c);
            i++;
        }
        return output.ToString();
    }

    /// <summary>SQL Server 的 VARCHAR 不写长度时只有 30 个字符，且不是 Unicode。</summary>
    private static string TextType(bool sqlServer) => sqlServer ? "NVARCHAR(MAX)" : "VARCHAR";

    private static string IfNull(List<string> args, bool sqlServer) =>
        args[1].StartsWith('\'') ? $"COALESCE(CAST({args[0]} AS {TextType(sqlServer)}), {args[1]})" : $"COALESCE({args[0]}, {args[1]})";

    private static string GroupConcat(List<string> args, bool sqlServer)
    {
        var at = args[0].IndexOf(" ORDER BY ", StringComparison.Ordinal);
        if (at < 0)
        {
            return $"string_agg(CAST({args[0]} AS {TextType(sqlServer)}), ',')";
        }
        var (value, order) = (args[0][..at], args[0][at..]);
        return sqlServer
            ? $"string_agg(CAST({value} AS {TextType(sqlServer)}), ',') WITHIN GROUP ({order.Trim()})"
            : $"string_agg(CAST({value} AS {TextType(sqlServer)}), ','{order})";
    }

    /// <summary>text[open] 是左括号：返回顶层逗号分隔的参数与右括号之后的位置（跳过字符串与嵌套括号）。</summary>
    private static (List<string> Args, int End) CallArgs(string text, int open)
    {
        var args = new List<string>();
        var current = new StringBuilder();
        var depth = 0;
        var inString = false;
        for (var i = open + 1; i < text.Length; i++)
        {
            var c = text[i];
            if (inString)
            {
                inString = c != '\'';
            }
            else if (c == '\'')
            {
                inString = true;
            }
            else if (c == '(')
            {
                depth++;
            }
            else if (c == ')')
            {
                if (depth == 0)
                {
                    args.Add(current.ToString().Trim());
                    return (args, i + 1);
                }
                depth--;
            }
            else if (c == ',' && depth == 0)
            {
                args.Add(current.ToString().Trim());
                current.Clear();
                continue;
            }
            current.Append(c);
        }
        throw new ArgumentException("括号不配对：" + text);
    }

    private static string AddSequenceId(string statement)
    {
        if (!statement.StartsWith("INSERT INTO ", StringComparison.OrdinalIgnoreCase))
        {
            return statement;
        }
        var open = statement.IndexOf('(', StringComparison.Ordinal);
        var close = statement.IndexOf(')', open + 1);
        if (open < 0 || close < 0)
        {
            return statement;
        }
        var table = statement["INSERT INTO ".Length..open].Trim();
        var columns = statement[(open + 1)..close];
        if (columns.Split(',').Any(column => column.Trim().Equals("id", StringComparison.OrdinalIgnoreCase)))
        {
            return statement;
        }
        var after = statement[(close + 1)..];
        var values = after.IndexOf("VALUES", StringComparison.OrdinalIgnoreCase);
        if (values < 0 || after[..values].Trim().Length > 0)
        {
            return statement;
        }
        var output = new StringBuilder();
        var depth = 0;
        var inString = false;
        foreach (var c in after[(values + "VALUES".Length)..])
        {
            if (inString)
            {
                inString = c != '\'';
                output.Append(c);
                continue;
            }
            if (c == '\'')
            {
                inString = true;
            }
            output.Append(c);
            if (c == '(')
            {
                if (depth == 0)
                {
                    output.Append("nextval('").Append(table).Append("_seq'), ");
                }
                depth++;
            }
            else if (c == ')')
            {
                depth--;
            }
        }
        return $"{statement[..open].TrimEnd()} (id, {columns}) VALUES{output}";
    }

    [GeneratedRegex(@"\b([a-z_]+) \+ 0\b")]
    private static partial Regex PlusZero();

    [GeneratedRegex("(?<!N)'(?:[^']|'')*'")]
    private static partial Regex StringLiteral();

    [GeneratedRegex(@"^INSERT INTO (\w+)\s*\(([^)]*)\)", RegexOptions.IgnoreCase)]
    private static partial Regex InsertColumns();
}
