// 本文件改写自 Quartz 2.5.2（org.quartz-scheduler:quartz:2.5.2）的 org/quartz/CronExpression.java 所依赖的 Java 语义：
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
// 改写声明：yudao-server-family 项目于 2026 年由 Java 改写为 C#，本文件不是 Quartz 的原文件；改动明细与归属见同目录 NOTICE。

using System.Text;

namespace Yudao.Framework.Job;

/// <summary>
/// Quartz 解析用到的 Java 字符串与字符语义（UTF-16 下标、<c>String#toUpperCase(Locale.US)</c>、
/// <c>Character#digit</c>、<c>Integer#parseInt</c>、<c>String#trim</c>、<c>StringTokenizer</c>）。
/// 越界与格式错误抛 <see cref="JavaRuntimeException"/>，消息按 JDK 17。
/// </summary>
internal static partial class JavaChars
{
    /// <summary><c>String#toUpperCase(Locale.US)</c>：逐码点映射，表由 JDK 17 生成；孤立的代理项不变。</summary>
    public static string ToUpperUs(string s)
    {
        var sb = new StringBuilder(s.Length);
        for (var i = 0; i < s.Length; i++)
        {
            int cp = s[i];
            var pair = false;
            if (char.IsHighSurrogate(s[i]) && i + 1 < s.Length && char.IsLowSurrogate(s[i + 1]))
            {
                cp = char.ConvertToUtf32(s[i], s[i + 1]);
                pair = true;
            }
            if (UpperSpecial.TryGetValue(cp, out var mapped))
            {
                sb.Append(mapped);
            }
            else if (pair)
            {
                sb.Append(s[i]).Append(s[i + 1]);
            }
            else
            {
                sb.Append(s[i]);
            }
            if (pair)
            {
                i++;
            }
        }
        return sb.ToString();
    }

    /// <summary><c>Character#digit(char, 10)</c>，不是十进制数字时返回 -1（含非 ASCII 的十进制数字）。</summary>
    public static int Digit(char c) => Digits.TryGetValue(c, out var v) ? v : -1;

    /// <summary><c>String#charAt</c>：越界抛 StringIndexOutOfBoundsException（JDK 17 的消息 <c>index 5, length 5</c>）。</summary>
    public static char CharAt(string s, int i)
    {
        if (i < 0 || i >= s.Length)
        {
            throw new JavaRuntimeException("java.lang.StringIndexOutOfBoundsException", "StringIndexOutOfBoundsException", $"index {i}, length {s.Length}");
        }
        return s[i];
    }

    /// <summary><c>String#substring(begin, end)</c>：越界抛 StringIndexOutOfBoundsException（JDK 17 的消息 <c>begin 0, end 5, length 3</c>）。</summary>
    public static string Substring(string s, int begin, int end)
    {
        if (begin < 0 || end > s.Length || begin > end)
        {
            throw new JavaRuntimeException("java.lang.StringIndexOutOfBoundsException", "StringIndexOutOfBoundsException", $"begin {begin}, end {end}, length {s.Length}");
        }
        return s.Substring(begin, end - begin);
    }

    /// <summary><c>String#trim</c>：去掉首尾不大于 U+0020 的码元。</summary>
    public static string Trim(string s)
    {
        var begin = 0;
        var end = s.Length;
        while (begin < end && s[begin] <= ' ')
        {
            begin++;
        }
        while (end > begin && s[end - 1] <= ' ')
        {
            end--;
        }
        return s.Substring(begin, end - begin);
    }

    /// <summary><c>new StringTokenizer(s, delims)</c>：按分隔码元切分，跳过空串。</summary>
    public static List<string> Tokens(string s, string delims)
    {
        var tokens = new List<string>();
        var i = 0;
        while (i < s.Length)
        {
            while (i < s.Length && delims.Contains(s[i], StringComparison.Ordinal))
            {
                i++;
            }
            var start = i;
            while (i < s.Length && !delims.Contains(s[i], StringComparison.Ordinal))
            {
                i++;
            }
            if (i > start)
            {
                tokens.Add(s.Substring(start, i - start));
            }
        }
        return tokens;
    }

    /// <summary><c>s.matches("^L-[0-9]*[W]?")</c>。</summary>
    public static bool IsLastDayToken(string s)
    {
        if (s.Length < 2 || s[0] != 'L' || s[1] != '-')
        {
            return false;
        }
        var i = 2;
        while (i < s.Length && s[i] >= '0' && s[i] <= '9')
        {
            i++;
        }
        if (i < s.Length && s[i] == 'W')
        {
            i++;
        }
        return i == s.Length;
    }

    /// <summary>
    /// <c>Integer#parseInt(s)</c>：可带一个正负号，数字按 <c>Character#digit(char, 10)</c>（含非 ASCII 的十进制数字），
    /// 超出 int 范围或格式不对时抛 NumberFormatException（消息 <c>For input string: "…"</c>）。
    /// </summary>
    public static int ParseInt(string s)
    {
        if (s.Length == 0)
        {
            throw NumberFormat(s);
        }
        var negative = false;
        var i = 0;
        long limit = -2147483647;
        var first = s[0];
        if (first < '0')
        {
            if (first == '-')
            {
                negative = true;
                limit = -2147483648L;
            }
            else if (first != '+')
            {
                throw NumberFormat(s);
            }
            if (s.Length == 1)
            {
                throw NumberFormat(s);
            }
            i++;
        }
        var multmin = limit / 10;
        long result = 0;
        while (i < s.Length)
        {
            var digit = Digit(s[i]);
            i++;
            if (digit < 0 || result < multmin)
            {
                throw NumberFormat(s);
            }
            result *= 10;
            if (result < limit + digit)
            {
                throw NumberFormat(s);
            }
            result -= digit;
        }
        return (int)(negative ? result : -result);
    }

    private static JavaRuntimeException NumberFormat(string s) =>
        new("java.lang.NumberFormatException", "NumberFormatException", "For input string: \"" + s + "\"");
}
