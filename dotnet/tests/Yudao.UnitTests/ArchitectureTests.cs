using NetArchTest.Rules;
using Xunit;
using Yudao.Framework.Common;
using Yudao.Module.System;

namespace Yudao.UnitTests;

/// <summary>
/// 依赖方向与可见性检查（dotnet/AGENTS.md 第 3 节）：项目引用挡不住的约定在这里守住。
/// Infra 模块建立后，在这里补「System 只使用 Infra 的 Api 命名空间」。
/// </summary>
public class ArchitectureTests
{
    private static readonly System.Reflection.Assembly Framework = typeof(CommonResult).Assembly;
    private static readonly System.Reflection.Assembly SystemModuleAssembly = typeof(SystemModule).Assembly;

    private static void AssertRule(NetArchTest.Rules.TestResult result, string rule)
    {
        var failing = result.FailingTypeNames ?? [];
        Assert.True(result.IsSuccessful, rule + "：" + string.Join(", ", failing));
    }

    [Fact]
    public void FrameworkDoesNotDependOnModules()
    {
        AssertRule(Types.InAssembly(Framework).ShouldNot().HaveDependencyOn("Yudao.Module").GetResult(),
            "Framework 不能引用业务模块");
    }

    [Fact]
    public void EntitiesAndRepositoriesAreInternal()
    {
        AssertRule(Types.InAssembly(SystemModuleAssembly).That().ResideInNamespace("Yudao.Module.System.Dal")
            .Should().NotBePublic().GetResult(), "实体映射只在模块内可见");
        AssertRule(Types.InAssembly(SystemModuleAssembly).That().HaveNameEndingWith("Repository")
            .Should().NotBePublic().GetResult(), "Repository 只在模块内可见");
    }

    [Fact]
    public void ControllersDoNotTouchDatabaseOrRedis()
    {
        AssertRule(Types.InAssembly(SystemModuleAssembly).That().HaveNameEndingWith("Controller")
            .ShouldNot().HaveDependencyOnAny("SqlSugar", "StackExchange.Redis", "Yudao.Module.System.Dal")
            .GetResult(), "Controller 只做取参、调用 Service、包装响应");
    }
}
