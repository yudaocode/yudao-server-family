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
// 改写声明：yudao-server-family 项目于 2026 年由 Java 改写为 C#，本文件不是 Quartz 的原文件；改动明细与归属见同目录 NOTICE。

namespace Yudao.Framework.Job;

/// <summary>
/// Cron 表达式不能解析，对应 Quartz 的 <c>java.text.ParseException</c>：<see cref="Exception.Message"/> 是 Quartz 的原文，
/// <see cref="ErrorOffset"/> 是 <c>ParseException#getErrorOffset</c>（Quartz 在多处传 -1 或 0，不是总指向出错位置）。
/// 解析时的 Java 运行时异常（越界、NumberFormatException 等）与 Quartz 一样转成
/// <c>Illegal cron expression format (java.lang.…)</c>、偏移 0；括号里的 JDK 文案按 JDK 17。
/// 本实现为有界解析加的两处拒绝（表达式超过 64 KiB、展开超过 2^20 次）不在 Quartz 里，偏移 0。
/// </summary>
public sealed class CronParseException : Exception
{
    public CronParseException(string message, int errorOffset)
        : base(message)
    {
        ErrorOffset = errorOffset;
    }

    /// <summary>Java <c>ParseException#getErrorOffset</c>。</summary>
    public int ErrorOffset { get; }
}
