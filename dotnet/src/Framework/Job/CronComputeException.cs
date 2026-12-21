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
/// 计算下一次触发时间时 Quartz 抛出的运行时异常（如某个字段的取值集合为空时 <c>TreeSet#first</c> 抛 NoSuchElementException，
/// 秒字段只写逗号的表达式就是这样）。文案同 Go <c>Cron#NextAfter</c> 返回的错误。
/// </summary>
public sealed class CronComputeException : InvalidOperationException
{
    internal CronComputeException(string expression, string javaException)
        : base($"计算 CRON 表达式 \"{expression}\" 的下一次触发时间失败：{javaException}")
    {
        JavaException = javaException;
    }

    /// <summary>Java 异常的简单类名，如 <c>NoSuchElementException</c>。</summary>
    public string JavaException { get; }
}
