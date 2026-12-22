using System.Diagnostics;
using System.Globalization;
using System.Text;
using Microsoft.Data.SqlClient;
using MySqlConnector;
using Npgsql;
using Yudao.Framework.Common.Exceptions;

namespace Yudao.Framework.ApiLog;

/// <summary>
/// 错误日志里异常相关的列（GlobalExceptionHandler#initExceptionLog），.NET 按下面的约定填写（见 dotnet/AGENTS.md 第 13 节）：
/// <list type="bullet">
/// <item>exception_name：异常类型全名（Java getClass().getName()）；</item>
/// <item>exception_message、exception_root_cause_message：安全摘要 <see cref="Summary"/>，根因取 InnerException 链的最后一个。
/// Java 记异常消息原文（hutool ExceptionUtil#getMessage）；消息原文可能带出请求值、SQL 参数或驱动回显的数据，这里不记（家族防御取舍）；</item>
/// <item>exception_stack_trace：<see cref="SafeStackTrace"/>（每层异常的类型全名、安全摘要与调用栈，不含消息），截到 3000 个码元；</item>
/// <item>class/file/method/line：异常栈的第一帧（Java getStackTrace()[0]）；async 状态机与 lambda 的帧换成所在的类型与方法名，
/// 没有 PDB 行号时文件为空、行号为 0。</item>
/// </list>
/// 应用日志记同一份安全文本，不记异常对象（<see cref="Exception.ToString"/> 带消息原文）。
/// </summary>
internal static class ApiLogExceptions
{
    public static ApiErrorLogRecord Fill(ApiErrorLogRecord record, Exception exception)
    {
        var root = exception;
        while (root.InnerException is { } inner)
        {
            root = inner;
        }
        var (className, fileName, methodName, line) = TopFrame(exception);
        return record with
        {
            ExceptionName = exception.GetType().FullName ?? exception.GetType().Name,
            ExceptionMessage = Summary(exception),
            ExceptionRootCauseMessage = Summary(root),
            ExceptionStackTrace = SafeStackTrace(exception),
            ExceptionClassName = className,
            ExceptionFileName = fileName,
            ExceptionMethodName = methodName,
            ExceptionLineNumber = line,
        };
    }

    /// <summary>
    /// 安全摘要：异常类型简称；数据库驱动异常另带错误号、错误名与 SQLSTATE（都是驱动的固定代码，不含数据），
    /// 如 <c>MySqlException: MySQL 1406 DataTooLong SQLSTATE 22001</c>、<c>PostgresException: PostgreSQL SQLSTATE 22001</c>
    /// （PostgreSQL 的消息、详情与约束名可能带出数据，只取 SQLSTATE；SQL Server 只取错误号与状态）；带 <see cref="SafeMessage"/> 标记的固定文案异常另带消息，
    /// 如 <c>FormatException: 文件 URL 无法解析</c>。
    /// </summary>
    public static string Summary(Exception exception) => exception switch
    {
        MySqlException mysql => string.Create(CultureInfo.InvariantCulture,
            $"{nameof(MySqlException)}: MySQL {mysql.Number} {mysql.ErrorCode} SQLSTATE {mysql.SqlState ?? ""}"),
        PostgresException postgres => $"{nameof(PostgresException)}: PostgreSQL SQLSTATE {postgres.SqlState}",
        SqlException sqlServer => string.Create(CultureInfo.InvariantCulture,
            $"{nameof(SqlException)}: SQL Server {sqlServer.Number} State {sqlServer.State}"),
        _ when SafeMessage.IsMarked(exception) => exception.GetType().Name + ": " + exception.Message,
        _ => exception.GetType().Name,
    };

    /// <summary>
    /// 不含消息原文的异常链：由外到内每层一行「类型全名 [摘要]」再接该层的调用栈，内层前加 <c>---&gt; </c>。
    /// </summary>
    public static string SafeStackTrace(Exception exception)
    {
        var builder = new StringBuilder();
        for (Exception? current = exception; current is not null; current = current.InnerException)
        {
            if (!ReferenceEquals(current, exception))
            {
                builder.Append(" ---> ");
            }
            builder.Append(current.GetType().FullName);
            var summary = Summary(current);
            if (summary != current.GetType().Name)
            {
                builder.Append(" [").Append(summary).Append(']');
            }
            builder.Append('\n');
            if (current.StackTrace is { Length: > 0 } stackTrace)
            {
                builder.Append(stackTrace).Append('\n');
            }
        }
        return builder.ToString();
    }

    private static (string ClassName, string FileName, string MethodName, int Line) TopFrame(Exception exception)
    {
        var frames = new StackTrace(exception, true).GetFrames();
        var frame = frames.FirstOrDefault(item => item.GetMethod() is not null);
        if (frame?.GetMethod() is not { } method)
        {
            return ("", "", "", 0);
        }
        var type = method.DeclaringType;
        var name = method.Name;
        // async 状态机 <方法>d__N.MoveNext、lambda 闭包 <>c 等编译器生成的类型：换成外层类型
        while (type is { DeclaringType: not null } && type.Name.StartsWith('<'))
        {
            if (name == "MoveNext" && type.Name.IndexOf('>', StringComparison.Ordinal) is var end and > 1)
            {
                name = type.Name[1..end];
            }
            type = type.DeclaringType;
        }
        var file = frame.GetFileName();
        return (type?.FullName ?? "", file is null ? "" : Path.GetFileName(file), name, frame.GetFileLineNumber());
    }
}
