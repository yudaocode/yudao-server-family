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

/// <summary>Java <c>TreeSet&lt;Integer&gt;</c> 用到的操作，有序列表实现。</summary>
internal sealed class SortedIntSet
{
    private readonly List<int> _values = [];

    public int Count => _values.Count;

    public IReadOnlyList<int> Values => _values;

    public bool IsEmpty => _values.Count == 0;

    public void Add(int value)
    {
        var index = _values.BinarySearch(value);
        if (index < 0)
        {
            _values.Insert(~index, value);
        }
    }

    public bool Contains(int value) => _values.BinarySearch(value) >= 0;

    /// <summary><c>TreeSet#first</c>，空集合抛 NoSuchElementException。</summary>
    public int First() => _values.Count == 0 ? throw JavaRuntimeException.NoSuchElement() : _values[0];

    /// <summary><c>TreeSet#last</c>，空集合抛 NoSuchElementException。</summary>
    public int Last() => _values.Count == 0 ? throw JavaRuntimeException.NoSuchElement() : _values[^1];

    /// <summary>不小于 <paramref name="value"/> 的最小值（Quartz 的 <c>tailSet(v).first()</c>）。</summary>
    public bool TryCeiling(int value, out int ceiling)
    {
        var index = _values.BinarySearch(value);
        if (index < 0)
        {
            index = ~index;
        }
        if (index < _values.Count)
        {
            ceiling = _values[index];
            return true;
        }
        ceiling = 0;
        return false;
    }
}
