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
// 改写声明：yudao-server-family 项目于 2026 年由 Java 改写为 C#（解析、校验部分），并为年份字段的展开加了上限；
// 改动明细与归属见同目录 NOTICE。

namespace Yudao.Framework.Job;

public sealed partial class CronExpression
{
    // 字段类型，与 Quartz 的常量一致
    private const int Second = 0;
    private const int Minute = 1;
    private const int Hour = 2;
    private const int DayOfMonth = 3;
    private const int Month = 4;
    private const int DayOfWeek = 5;
    private const int Year = 6;

    private const int AllSpecInt = 99; // '*'
    private const int NoSpecInt = 98; // '?'
    private const int MaxLastDayOffset = 30;
    private const int LastDayOffsetStart = 32; // "L-30"
    private const int LastDayOffsetEnd = LastDayOffsetStart + MaxLastDayOffset; // 'L'

    /// <summary>解析的表达式长度上限（UTF-8 字节）。Quartz 不限长度；<c>infra_job.cron_expression</c> 是 varchar(32)，先于分词拒绝。</summary>
    internal const int MaxExpressionLength = 64 << 10;

    /// <summary>
    /// 整个表达式解析时展开的迭代上限（按 Java 循环的迭代次数，单个取值计 1 次，各字段、各段累计，「L」「W」「#」同样每个计 1 次）。
    /// 超过的年份表达式 Java 需要同样多次 TreeSet 插入，实测耗尽 256 MB 堆或数值回绕不终止，这里一律按表达式不正确拒绝。
    /// </summary>
    internal const long MaxExpandSteps = 1 << 20;

    /// <summary>
    /// getTimeAfter 每轮先判断年份大于 2999 即返回 null，大于它的取值只经 tailSet(year).first() 取出后设进 Calendar、下一轮即返回 null：
    /// 取哪一个结果都相同，所以统一记为哨兵 <see cref="YearBeyond"/>，不保存原值。
    /// </summary>
    private const int MaxRelevantYear = 2999;
    private const int YearBeyond = MaxRelevantYear + 1;

    private static readonly Dictionary<string, int> MonthMap = new()
    {
        ["JAN"] = 0,
        ["FEB"] = 1,
        ["MAR"] = 2,
        ["APR"] = 3,
        ["MAY"] = 4,
        ["JUN"] = 5,
        ["JUL"] = 6,
        ["AUG"] = 7,
        ["SEP"] = 8,
        ["OCT"] = 9,
        ["NOV"] = 10,
        ["DEC"] = 11,
    };

    private static readonly Dictionary<string, int> DayMap = new()
    {
        ["SUN"] = 1,
        ["MON"] = 2,
        ["TUE"] = 3,
        ["WED"] = 4,
        ["THU"] = 5,
        ["FRI"] = 6,
        ["SAT"] = 7,
    };

    private readonly SortedIntSet _seconds = new();
    private readonly SortedIntSet _minutes = new();
    private readonly SortedIntSet _hours = new();
    private readonly SortedIntSet _daysOfMonth = new();
    private readonly SortedIntSet _nearestWeekdays = new();
    private readonly SortedIntSet _months = new();
    private readonly SortedIntSet _daysOfWeek = new();
    private readonly SortedIntSet _years = new();

    private bool _lastDayOfWeek;
    private int _nthDayOfWeek;
    private long _expandSteps;

    /// <summary>CronExpression#buildExpression：Java 运行时异常转成 <c>Illegal cron expression format (…)</c>，偏移 0。</summary>
    private void BuildExpression(string expression)
    {
        try
        {
            var exprOn = Second;
            var tokens = JavaChars.Tokens(expression, " \t");
            if (tokens.Count > 7)
            {
                throw new CronParseException("Invalid expression has too many terms: " + expression, -1);
            }
            foreach (var token in tokens)
            {
                if (exprOn > Year)
                {
                    break;
                }
                var expr = JavaChars.Trim(token);

                // L 不能和其它星期值并用
                if (exprOn == DayOfWeek && expr.Contains('L', StringComparison.Ordinal) && expr.Length > 1 && expr.Contains(',', StringComparison.Ordinal))
                {
                    throw new CronParseException("Support for specifying 'L' with other days of the week is not implemented", -1);
                }
                if (exprOn == DayOfWeek)
                {
                    var first = expr.IndexOf('#', StringComparison.Ordinal);
                    if (first != -1 && expr.IndexOf('#', first + 1) != -1)
                    {
                        throw new CronParseException("Support for specifying multiple \"nth\" days is not implemented.", -1);
                    }
                }

                foreach (var v in JavaChars.Tokens(expr, ","))
                {
                    StoreExpressionVals(0, v, exprOn);
                }
                exprOn++;
            }

            if (exprOn <= DayOfWeek)
            {
                throw new CronParseException("Unexpected end of expression.", expression.Length);
            }
            if (exprOn <= Year)
            {
                StoreExpressionVals(0, "*", Year);
            }

            var dayOfMSpec = !_daysOfMonth.Contains(NoSpecInt);
            var dayOfWSpec = !_daysOfWeek.Contains(NoSpecInt);
            if ((!dayOfMSpec || dayOfWSpec) && (!dayOfWSpec || dayOfMSpec))
            {
                throw new CronParseException(
                    "Support for specifying both a day-of-week AND a day-of-month parameter is not implemented.", 0);
            }
        }
        catch (JavaRuntimeException e)
        {
            throw new CronParseException("Illegal cron expression format (" + e.JavaText + ")", 0);
        }
    }

    private int StoreExpressionVals(int pos, string s, int type)
    {
        var incr = 0;
        var i = SkipWhiteSpace(pos, s);
        if (i >= s.Length)
        {
            return i;
        }
        var c = s[i];
        if (c >= 'A' && c <= 'Z' && s != "L" && s != "LW" && !JavaChars.IsLastDayToken(s))
        {
            var sub = JavaChars.Substring(s, i, i + 3);
            var sval = -1;
            var eval = -1;
            if (type == Month)
            {
                sval = MonthNumber(sub) + 1;
                if (sval <= 0)
                {
                    throw new CronParseException("Invalid Month value: '" + sub + "'", i);
                }
                if (s.Length > i + 3)
                {
                    c = s[i + 3];
                    if (c == '-')
                    {
                        i += 4;
                        sub = JavaChars.Substring(s, i, i + 3);
                        eval = MonthNumber(sub) + 1;
                        if (eval <= 0)
                        {
                            throw new CronParseException("Invalid Month value: '" + sub + "'", i);
                        }
                    }
                }
            }
            else if (type == DayOfWeek)
            {
                sval = DayOfWeekNumber(sub);
                if (sval < 0)
                {
                    throw new CronParseException("Invalid Day-of-Week value: '" + sub + "'", i);
                }
                if (s.Length > i + 3)
                {
                    c = s[i + 3];
                    if (c == '-')
                    {
                        i += 4;
                        sub = JavaChars.Substring(s, i, i + 3);
                        eval = DayOfWeekNumber(sub);
                        if (eval < 0)
                        {
                            throw new CronParseException("Invalid Day-of-Week value: '" + sub + "'", i);
                        }
                    }
                    else if (c == '#')
                    {
                        i += 4;
                        _nthDayOfWeek = ParseNth(s, i);
                    }
                    else if (c == 'L')
                    {
                        _lastDayOfWeek = true;
                        i++;
                    }
                }
            }
            else
            {
                throw new CronParseException("Illegal characters for this position: '" + sub + "'", i);
            }
            if (eval != -1)
            {
                incr = 1;
            }
            AddToSet(sval, eval, incr, type);
            return i + 3;
        }

        if (c == '?')
        {
            i++;
            if (i + 1 < s.Length && s[i] != ' ' && s[i + 1] != '\t')
            {
                throw new CronParseException("Illegal character after '?': " + s[i], i);
            }
            if (type != DayOfWeek && type != DayOfMonth)
            {
                throw new CronParseException("'?' can only be specified for Day-of-Month or Day-of-Week.", i);
            }
            if (type == DayOfWeek && !_daysOfMonth.IsEmpty && _daysOfMonth.Last() == NoSpecInt)
            {
                throw new CronParseException("'?' can only be specified for Day-of-Month -OR- Day-of-Week.", i);
            }
            AddToSet(NoSpecInt, -1, 0, type);
            return i;
        }

        if (c == '*' || c == '/')
        {
            if (c == '*' && i + 1 >= s.Length)
            {
                AddToSet(AllSpecInt, -1, incr, type);
                return i + 1;
            }
            else if (c == '/' && (i + 1 >= s.Length || s[i + 1] == ' ' || s[i + 1] == '\t'))
            {
                throw new CronParseException("'/' must be followed by an integer.", i);
            }
            else if (c == '*')
            {
                i++;
            }
            c = JavaChars.CharAt(s, i);
            if (c == '/')
            {
                i++;
                if (i >= s.Length)
                {
                    throw new CronParseException("Unexpected end of string.", i);
                }
                // Quartz 的 findNextWhiteSpace 条件恒真，总是取到结尾
                incr = JavaChars.ParseInt(JavaChars.Substring(s, i, s.Length));
                i++;
                if (incr > 10)
                {
                    i++;
                }
                CheckIncrementRange(incr, type, i);
            }
            else
            {
                incr = 1;
            }
            AddToSet(AllSpecInt, -1, incr, type);
            return i;
        }
        else if (c == 'L')
        {
            if (type < DayOfMonth)
            {
                throw new CronParseException("'L' not expected in seconds, minutes or hours fields.", i);
            }
            i++;
            if (type == DayOfWeek)
            {
                AddToSet(7, 7, 0, type);
            }
            if (type == DayOfMonth)
            {
                var dom = LastDayOffsetEnd;
                var nearestWeekday = false;
                if (s.Length > i)
                {
                    c = s[i];
                    if (c == '-')
                    {
                        var (offset, next) = GetValue(0, s, i + 1);
                        if (offset > MaxLastDayOffset)
                        {
                            throw new CronParseException("Offset from last day must be <= " + MaxLastDayOffset, i + 1);
                        }
                        dom -= offset;
                        i = next;
                    }
                    if (s.Length > i)
                    {
                        c = s[i];
                        if (c == 'W')
                        {
                            nearestWeekday = true;
                            i++;
                        }
                    }
                }
                Expand(1);
                if (nearestWeekday)
                {
                    _nearestWeekdays.Add(dom);
                }
                else
                {
                    _daysOfMonth.Add(dom);
                }
            }
            return i;
        }
        else if (c >= '0' && c <= '9')
        {
            var val = c - '0';
            i++;
            if (i >= s.Length)
            {
                AddToSet(val, -1, -1, type);
            }
            else
            {
                c = s[i];
                if (c >= '0' && c <= '9')
                {
                    (val, i) = GetValue(val, s, i);
                }
                i = CheckNext(i, s, val, type);
                return i;
            }
        }
        else
        {
            throw new CronParseException("Unexpected character: " + c, i);
        }
        return i;
    }

    /// <summary>「#」之后到结尾按 <c>Integer#parseInt</c> 取第几个，必须在 1 到 5 之间；任何失败都是同一条 ParseException，偏移为 <paramref name="i"/>。</summary>
    private static int ParseNth(string s, int i)
    {
        try
        {
            var nth = JavaChars.ParseInt(JavaChars.Substring(s, i, s.Length));
            if (nth < 1 || nth > 5)
            {
                throw JavaRuntimeException.IllegalArgument("nth");
            }
            return nth;
        }
        catch (JavaRuntimeException)
        {
            throw new CronParseException("A numeric value between 1 and 5 must follow the '#' option", i);
        }
    }

    private static void CheckIncrementRange(int incr, int type, int idxPos)
    {
        if (incr > 59 && (type == Second || type == Minute))
        {
            throw new CronParseException("Increment >= 60 : " + incr, idxPos);
        }
        else if (incr > 23 && type == Hour)
        {
            throw new CronParseException("Increment >= 24 : " + incr, idxPos);
        }
        else if (incr > 31 && type == DayOfMonth)
        {
            throw new CronParseException("Increment >= 31 : " + incr, idxPos);
        }
        else if (incr > 7 && type == DayOfWeek)
        {
            throw new CronParseException("Increment >= 7 : " + incr, idxPos);
        }
        else if (incr > 12 && type == Month)
        {
            throw new CronParseException("Increment >= 12 : " + incr, idxPos);
        }
    }

    private int CheckNext(int pos, string s, int val, int type)
    {
        var end = -1;
        var i = pos;
        if (i >= s.Length)
        {
            AddToSet(val, end, -1, type);
            return i;
        }
        var c = s[pos];

        if (c == 'L')
        {
            if (type == DayOfWeek)
            {
                if (val < 1 || val > 7)
                {
                    throw new CronParseException("Day-of-Week values must be between 1 and 7", -1);
                }
                _lastDayOfWeek = true;
            }
            else
            {
                throw new CronParseException("'L' option is not valid here. (pos=" + i + ")", i);
            }
            Expand(1);
            GetSet(type).Add(val);
            i++;
            return i;
        }

        if (c == 'W')
        {
            if (type != DayOfMonth)
            {
                throw new CronParseException("'W' option is not valid here. (pos=" + i + ")", i);
            }
            if (val > 31)
            {
                throw new CronParseException(
                    "The 'W' option does not make sense with values larger than 31 (max number of days in a month)", i);
            }
            Expand(1);
            _nearestWeekdays.Add(val);
            i++;
            return i;
        }

        if (c == '#')
        {
            if (type != DayOfWeek)
            {
                throw new CronParseException("'#' option is not valid here. (pos=" + i + ")", i);
            }
            i++;
            _nthDayOfWeek = ParseNth(s, i);
            Expand(1);
            GetSet(type).Add(val);
            i++;
            return i;
        }

        if (c == '-')
        {
            i++;
            c = JavaChars.CharAt(s, i);
            var v = JavaChars.ParseInt(c.ToString());
            end = v;
            i++;
            if (i >= s.Length)
            {
                AddToSet(val, end, 1, type);
                return i;
            }
            c = s[i];
            if (c >= '0' && c <= '9')
            {
                (end, i) = GetValue(v, s, i);
            }
            if (i < s.Length && (c = s[i]) == '/')
            {
                i++;
                c = JavaChars.CharAt(s, i);
                var v2 = JavaChars.ParseInt(c.ToString());
                i++;
                if (i >= s.Length)
                {
                    AddToSet(val, end, v2, type);
                    return i;
                }
                c = s[i];
                if (c >= '0' && c <= '9')
                {
                    var (v3, next) = GetValue(v2, s, i);
                    AddToSet(val, end, v3, type);
                    return next;
                }
                AddToSet(val, end, v2, type);
                return i;
            }
            AddToSet(val, end, 1, type);
            return i;
        }

        if (c == '/')
        {
            if (i + 1 >= s.Length || s[i + 1] == ' ' || s[i + 1] == '\t')
            {
                throw new CronParseException("'/' must be followed by an integer.", i);
            }
            i++;
            c = s[i];
            var v2 = JavaChars.ParseInt(c.ToString());
            i++;
            if (i >= s.Length)
            {
                CheckIncrementRange(v2, type, i);
                AddToSet(val, end, v2, type);
                return i;
            }
            c = s[i];
            if (c >= '0' && c <= '9')
            {
                var (v3, next) = GetValue(v2, s, i);
                CheckIncrementRange(v3, type, i);
                AddToSet(val, end, v3, type);
                return next;
            }
            throw new CronParseException("Unexpected character '" + c + "' after '/'", i);
        }

        AddToSet(val, end, 0, type);
        i++;
        return i;
    }

    private void AddToSet(int val, int end, int incr, int type)
    {
        var set = GetSet(type);

        if (type == Second || type == Minute)
        {
            if ((val < 0 || val > 59 || end > 59) && val != AllSpecInt)
            {
                throw new CronParseException("Minute and Second values must be between 0 and 59", -1);
            }
        }
        else if (type == Hour)
        {
            if ((val < 0 || val > 23 || end > 23) && val != AllSpecInt)
            {
                throw new CronParseException("Hour values must be between 0 and 23", -1);
            }
        }
        else if (type == DayOfMonth)
        {
            if ((val < 1 || val > 31 || end > 31) && val != AllSpecInt && val != NoSpecInt)
            {
                throw new CronParseException("Day of month values must be between 1 and 31", -1);
            }
        }
        else if (type == Month)
        {
            if ((val < 1 || val > 12 || end > 12) && val != AllSpecInt)
            {
                throw new CronParseException("Month values must be between 1 and 12", -1);
            }
        }
        else if (type == DayOfWeek)
        {
            if ((val == 0 || val > 7 || end > 7) && val != AllSpecInt && val != NoSpecInt)
            {
                throw new CronParseException("Day-of-Week values must be between 1 and 7", -1);
            }
        }

        if ((incr == 0 || incr == -1) && val != AllSpecInt)
        {
            Expand(1);
            if (type == Year && val > MaxRelevantYear)
            {
                set.Add(YearBeyond); // 单个年份同样记为哨兵
            }
            else if (val != -1)
            {
                set.Add(val);
            }
            else
            {
                set.Add(NoSpecInt);
            }
            return;
        }

        var startAt = val;
        var stopAt = end;
        if (val == AllSpecInt && incr <= 0)
        {
            incr = 1;
            set.Add(AllSpecInt); // 标记，同时照常填值
        }

        switch (type)
        {
            case Second:
            case Minute:
                (stopAt, startAt) = DefaultRange(stopAt, startAt, 59, 0);
                break;
            case Hour:
                (stopAt, startAt) = DefaultRange(stopAt, startAt, 23, 0);
                break;
            case DayOfMonth:
                (stopAt, startAt) = DefaultRange(stopAt, startAt, 31, 1);
                break;
            case Month:
                (stopAt, startAt) = DefaultRange(stopAt, startAt, 12, 1);
                break;
            case DayOfWeek:
                (stopAt, startAt) = DefaultRange(stopAt, startAt, 7, 1);
                break;
            case Year:
                (stopAt, startAt) = DefaultRange(stopAt, startAt, _maxYear, 1970);
                break;
            default:
                break;
        }

        // 范围的终点小于起点时跨界：加上该字段的最大值，再取模
        var max = -1;
        if (stopAt < startAt)
        {
            switch (type)
            {
                case Second:
                case Minute:
                    max = 60;
                    break;
                case Hour:
                    max = 24;
                    break;
                case Month:
                    max = 12;
                    break;
                case DayOfWeek:
                    max = 7;
                    break;
                case DayOfMonth:
                    max = 31;
                    break;
                default:
                    throw JavaRuntimeException.IllegalArgument("Start year must be less than stop year");
            }
            stopAt = unchecked(stopAt + max);
        }

        // int 运算：步长很大时与 Java 一样溢出回绕。年份字段的取值范围不受校验（Quartz 只校验其它字段），
        // 「1970-2147483647」或大步长回绕会让 Java 展开数十亿次乃至不终止，这里按 ExpandYear 有界展开；
        // 每轮按 Java 这段循环的迭代次数计入全表达式的预算（年份跳过的区间按跳过的次数计）
        for (var i = startAt; i <= stopAt;)
        {
            if (type == Year)
            {
                var (nextYear, done, steps) = ExpandYear(i, stopAt, incr);
                Expand(steps);
                if (done)
                {
                    return;
                }
                i = nextYear;
                continue;
            }
            Expand(1);
            if (max == -1)
            {
                set.Add(i);
            }
            else
            {
                var i2 = i % max;
                if (i2 == 0 && (type == Month || type == DayOfWeek || type == DayOfMonth))
                {
                    i2 = max;
                }
                set.Add(i2);
            }
            i = unchecked(i + incr);
        }
    }

    /// <summary>计入展开的迭代次数，超过 <see cref="MaxExpandSteps"/> 时按表达式不正确拒绝。</summary>
    private void Expand(long n)
    {
        _expandSteps += n;
        if (_expandSteps > MaxExpandSteps)
        {
            throw new CronParseException("Expression expands too many values", 0);
        }
    }

    /// <summary>
    /// 年份展开循环的一段，与 Java 的 <c>for (i = startAt; i &lt;= stopAt; i += incr)</c> 结果等价：1..2999 的取值照常加入；
    /// 大于 2999 的一段记为哨兵，直接跳到这一段最后一个不大于 stopAt 的值再加步长（回绕或结束）；不大于 0 的一段整段跳过（不会溢出）。
    /// 返回下一轮的 i、done 表示循环结束、steps 为这一段相当于 Java 的迭代次数。
    /// </summary>
    private (int Next, bool Done, long Steps) ExpandYear(int i, int stopAt, int incr)
    {
        if (i <= 0)
        {
            // 跳到第一个不小于 1 的值：i + k*incr ≤ incr，不会溢出
            var k = (1 - (long)i + incr - 1) / incr;
            return ((int)(i + (k * incr)), false, k);
        }
        if (i > MaxRelevantYear)
        {
            _years.Add(YearBeyond);
            var k = ((long)stopAt - i) / incr;
            var after = i + ((k + 1) * incr);
            if (after > int.MaxValue)
            {
                return (unchecked((int)after), false, k + 1); // int 溢出回绕为负数，Java 继续循环
            }
            return (0, true, k + 1);
        }
        _years.Add(i);
        return (unchecked(i + incr), false, 1); // i ≤ 2999、incr ≤ int.MaxValue：int 加法与 Java 一样回绕
    }

    private static (int Stop, int Start) DefaultRange(int stopAt, int startAt, int stopDefault, int startDefault)
    {
        if (stopAt == -1)
        {
            stopAt = stopDefault;
        }
        if (startAt == -1 || startAt == AllSpecInt)
        {
            startAt = startDefault;
        }
        return (stopAt, startAt);
    }

    /// <summary>
    /// 从 <paramref name="i"/> 起读连续的 ASCII 数字，拼在 <paramref name="v"/> 之后按 <c>Integer#parseInt</c> 取值；
    /// 返回值与之后的位置（读到结尾时位置为长度加一，同 Quartz）。
    /// </summary>
    private static (int Value, int Pos) GetValue(int v, string s, int i)
    {
        var c = JavaChars.CharAt(s, i);
        var digits = new System.Text.StringBuilder(v.ToString(System.Globalization.CultureInfo.InvariantCulture));
        while (c >= '0' && c <= '9')
        {
            digits.Append(c);
            i++;
            if (i >= s.Length)
            {
                break;
            }
            c = s[i];
        }
        var pos = i < s.Length ? i : i + 1;
        return (JavaChars.ParseInt(digits.ToString()), pos);
    }

    private static int SkipWhiteSpace(int i, string s)
    {
        while (i < s.Length && (s[i] == ' ' || s[i] == '\t'))
        {
            i++;
        }
        return i;
    }

    private static int MonthNumber(string s) => MonthMap.TryGetValue(s, out var v) ? v : -1;

    private static int DayOfWeekNumber(string s) => DayMap.TryGetValue(s, out var v) ? v : -1;

    private SortedIntSet GetSet(int type) => type switch
    {
        Second => _seconds,
        Minute => _minutes,
        Hour => _hours,
        DayOfMonth => _daysOfMonth,
        Month => _months,
        DayOfWeek => _daysOfWeek,
        _ => _years,
    };
}
