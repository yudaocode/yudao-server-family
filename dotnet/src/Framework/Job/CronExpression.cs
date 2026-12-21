// 本文件改写自 Quartz 2.5.2（org.quartz-scheduler:quartz:2.5.2）的 org/quartz/CronExpression.java：
//
//   All content copyright Terracotta, Inc., unless otherwise indicated. All rights reserved.
//   Copyright IBM Corp. 2024, 2025
//
// Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except in compliance
// with the License. A copy of the License is in the LICENSE file of this directory, or at
// http://www.apache.org/licenses/LICENSE-2.0. Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
// either express or implied. See the License for the specific language governing permissions and limitations
// under the License.
//
// 改写声明：yudao-server-family 项目于 2026 年由 Java 改写为 C#（解析、校验与 getTimeAfter），Calendar 换成
// JavaGregorianCalendar 的宽松换算，运行时异常改为 CronParseException、CronComputeException，并为解析加了工作量上限；
// 改动明细与归属见同目录 NOTICE。

namespace Yudao.Framework.Job;

/// <summary>
/// Cron 表达式，移植自 Quartz 2.5.2 的 <c>org.quartz.CronExpression</c>（Apache-2.0，见同目录 LICENSE、NOTICE）。
/// 校验与下一次触发时间与 Java 逐条一致（差分样本在 <c>tests/UnitTests/Job/testdata</c>），包括它的已知怪癖：
/// 月份与星期名称之后的步长被忽略、跨界范围、「L」「W」「#」的组合、99 与 98 被当作「*」与「?」的标记、
/// 夏令时切换时按 Java <c>GregorianCalendar</c> 的宽松换算。
/// 表达式先按 <c>Locale.US</c> 转大写再解析；<see cref="ToString"/> 返回转大写后的文本（同 Java <c>getCronExpression</c>）。
/// 秒到年共 6 或 7 段，日与星期必须有一个是「?」；年份字段默认到加载年份加 100。
/// 实例创建后不可变，可以多线程并发调用 <see cref="GetNextValidTimeAfter"/>。
/// </summary>
public sealed partial class CronExpression
{
    private static readonly int DefaultMaxYear = DateTime.Now.Year + 100;

    private readonly string _expression;
    private readonly TimeZoneInfo _timeZone;
    private readonly ZoneOffsets _zoneOffsets;
    private readonly int _maxYear;
    private readonly TimeProvider _timeProvider;

    /// <summary>
    /// <c>new CronExpression(String)</c> 加 <c>setTimeZone</c>：先按 <c>Locale.US</c> 转大写再解析。
    /// </summary>
    /// <param name="expression">Cron 表达式。</param>
    /// <param name="timeZone">计算触发时间用的时区。</param>
    /// <exception cref="ArgumentNullException">表达式或时区为 null（Java 为 IllegalArgumentException）。</exception>
    /// <exception cref="CronParseException">不能解析（Java ParseException）。</exception>
    public CronExpression(string expression, TimeZoneInfo timeZone)
        : this(expression, timeZone, DefaultMaxYear, TimeProvider.System)
    {
    }

    /// <summary>
    /// 测试入口：<paramref name="maxYear"/> 对应 Java 的 <c>MAX_YEAR</c>（类加载时的当前年份加 100，样本在 2026 年生成，取 2126），
    /// <paramref name="timeProvider"/> 供「W」计算取当前时刻（Quartz 用 <c>Calendar.getInstance()</c>，未清零的毫秒参与比较）。
    /// </summary>
    internal CronExpression(string expression, TimeZoneInfo timeZone, int maxYear, TimeProvider timeProvider)
    {
        ArgumentNullException.ThrowIfNull(expression);
        ArgumentNullException.ThrowIfNull(timeZone);
        ArgumentNullException.ThrowIfNull(timeProvider);
        _timeZone = timeZone;
        _zoneOffsets = ZoneOffsets.For(timeZone);
        _maxYear = maxYear;
        _timeProvider = timeProvider;
        // 长度超过上限时不分词、直接按不正确拒绝，分词与逐段校验的工作量随之有界
        if (System.Text.Encoding.UTF8.GetByteCount(expression) > MaxExpressionLength)
        {
            throw new CronParseException("Expression is too long", 0);
        }
        _expression = JavaChars.ToUpperUs(expression);
        BuildExpression(_expression);
    }

    /// <summary>Java <c>MAX_YEAR</c>：年份字段默认展开到这一年（加载年份加 100）。</summary>
    public static int MaxYear => DefaultMaxYear;

    /// <summary>计算触发时间用的时区。</summary>
    public TimeZoneInfo TimeZone => _timeZone;

    /// <summary>Java <c>getCronExpression</c>：转大写后的表达式。</summary>
    public string Expression => _expression;

    /// <summary>Java <c>toString</c>：转大写后的表达式。</summary>
    public override string ToString() => _expression;

    /// <summary>
    /// Java <c>CronExpression#isValidExpression</c>：表达式能否解析。null 与 Java 一样抛 <see cref="ArgumentNullException"/>，
    /// 不返回 false。
    /// </summary>
    public static bool IsValidExpression(string expression)
    {
        ArgumentNullException.ThrowIfNull(expression);
        try
        {
            _ = new CronExpression(expression, TimeZoneInfo.Utc);
        }
        catch (CronParseException)
        {
            return false;
        }
        return true;
    }

    /// <summary>Java <c>CronExpression#validateExpression</c>：不能解析时抛 <see cref="CronParseException"/>。</summary>
    public static void ValidateExpression(string expression)
    {
        ArgumentNullException.ThrowIfNull(expression);
        _ = new CronExpression(expression, TimeZoneInfo.Utc);
    }

    /// <summary>
    /// Java <c>getNextValidTimeAfter(Date)</c>（即 <c>getTimeAfter</c>）：<paramref name="after"/> 之后（不含）的下一次触发时刻，
    /// 按构造时的时区计算，毫秒被忽略（先加一秒再清零毫秒）；返回值带该时区的偏移。没有更多触发时间时返回 null
    /// （年份已过、超过 <see cref="MaxYear"/> 或 2999 年）。
    /// </summary>
    /// <exception cref="CronComputeException">Quartz 计算时抛出运行时异常（某个字段的取值集合为空）。</exception>
    public DateTimeOffset? GetNextValidTimeAfter(DateTimeOffset after)
    {
        long? millis;
        try
        {
            millis = TimeAfter(after.ToUnixTimeMilliseconds());
        }
        catch (JavaRuntimeException e)
        {
            throw new CronComputeException(_expression, e.Name);
        }
        return millis is { } value
            ? TimeZoneInfo.ConvertTime(DateTimeOffset.FromUnixTimeMilliseconds(value), _timeZone)
            : null;
    }

    /// <summary>
    /// yudao <c>CronUtils#getNextTimes</c>：从 <paramref name="now"/> 起连续 <paramref name="count"/> 个触发时刻，
    /// 没有更多时提前结束。
    /// </summary>
    public IReadOnlyList<DateTimeOffset> GetNextTimes(DateTimeOffset now, int count)
    {
        var times = new List<DateTimeOffset>(Math.Clamp(count, 0, 64));
        for (var i = 0; i < count; i++)
        {
            if (GetNextValidTimeAfter(now) is not { } next)
            {
                break;
            }
            times.Add(next);
            now = next;
        }
        return times;
    }
}
