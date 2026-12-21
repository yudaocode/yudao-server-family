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
/// Java 运行时异常（越界、NumberFormatException、NoSuchElementException 等）的替身：解析时由 <see cref="CronExpression"/> 转成
/// <see cref="CronParseException"/>（Quartz 的 <c>Illegal cron expression format (…)</c>），计算时转成 <see cref="CronComputeException"/>。
/// </summary>
internal sealed class JavaRuntimeException : Exception
{
    public JavaRuntimeException(string javaClass, string name, string? javaMessage)
        : base(javaMessage ?? javaClass)
    {
        JavaClass = javaClass;
        Name = name;
        JavaMessage = javaMessage;
    }

    /// <summary>全限定类名，如 <c>java.lang.NumberFormatException</c>。</summary>
    public string JavaClass { get; }

    /// <summary>简单类名，如 <c>NumberFormatException</c>。</summary>
    public string Name { get; }

    /// <summary>Java 异常的消息，没有消息时为 null。</summary>
    public string? JavaMessage { get; }

    /// <summary>Java <c>Throwable#toString</c>：类名，有消息时加 <c>: 消息</c>。</summary>
    public string JavaText => JavaMessage is null ? JavaClass : JavaClass + ": " + JavaMessage;

    public static JavaRuntimeException NoSuchElement() => new("java.util.NoSuchElementException", "NoSuchElementException", null);

    public static JavaRuntimeException IllegalArgument(string message) => new("java.lang.IllegalArgumentException", "IllegalArgumentException", message);

    public static JavaRuntimeException UnsupportedOperation() => new("java.lang.UnsupportedOperationException", "UnsupportedOperationException", null);
}
