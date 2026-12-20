using NetArchTest.Rules;
using Xunit;
using Yudao.Framework.Common.Pojo;
using Yudao.Module.Infra;
using Yudao.Module.System;

namespace Yudao.UnitTests;

/// <summary>
/// 依赖方向与可见性检查（dotnet/AGENTS.md 第 3 节）：项目引用挡不住的约定在这里守住。
/// </summary>
public class ArchitectureTests
{
    private static readonly System.Reflection.Assembly Framework = typeof(CommonResult).Assembly;
    private static readonly System.Reflection.Assembly SystemModuleAssembly = typeof(SystemModule).Assembly;
    private static readonly System.Reflection.Assembly InfraModuleAssembly = typeof(InfraModule).Assembly;

    public static TheoryData<string> ModuleNames => ["System", "Infra"];

    private static System.Reflection.Assembly ModuleAssembly(string name) => name == "System" ? SystemModuleAssembly : InfraModuleAssembly;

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
    public void InfraDoesNotDependOnSystem()
    {
        AssertRule(Types.InAssembly(InfraModuleAssembly).ShouldNot().HaveDependencyOn("Yudao.Module.System").GetResult(),
            "Infra 不能引用 System");
    }

    [Fact]
    public void SystemOnlyUsesInfraApi()
    {
        // 按类型全名比较：根命名空间是 Api 的前缀，不能直接按命名空间排除。编译器生成的顶层类型（如 <PrivateImplementationDetails>，
        // 常量数组与长字符串 switch 会生成）每个程序集各有一份、同名，不算 Infra 的类型
        var nonApiTypes = InfraModuleAssembly.GetTypes().Where(type => !type.IsNested).Select(type => type.FullName).OfType<string>()
            .Where(name => !name.StartsWith("Yudao.Module.Infra.Api.", StringComparison.Ordinal) && !name.StartsWith('<')).ToArray();
        Assert.NotEmpty(nonApiTypes);
        AssertRule(Types.InAssembly(SystemModuleAssembly).ShouldNot().HaveDependencyOnAny(nonApiTypes).GetResult(),
            "System 只能使用 Infra 的 Api 命名空间");
    }

    [Theory]
    [MemberData(nameof(ModuleNames))]
    public void EntitiesAndRepositoriesAreInternal(string module)
    {
        var assembly = ModuleAssembly(module);
        AssertRule(Types.InAssembly(assembly).That().ResideInNamespace($"Yudao.Module.{module}.Dal")
            .Should().NotBePublic().GetResult(), "实体映射只在模块内可见");
        AssertRule(Types.InAssembly(assembly).That().HaveNameEndingWith("Repository")
            .Should().NotBePublic().GetResult(), "Repository 只在模块内可见");
    }

    [Theory]
    [MemberData(nameof(ModuleNames))]
    public void ControllersDoNotTouchDatabaseOrRedis(string module)
    {
        AssertRule(Types.InAssembly(ModuleAssembly(module)).That().HaveNameEndingWith("Controller")
            .ShouldNot().HaveDependencyOnAny("SqlSugar", "StackExchange.Redis", $"Yudao.Module.{module}.Dal")
            .GetResult(), "Controller 只做取参、调用 Service、包装响应");
    }

    /// <summary>
    /// 应用日志不记异常对象（dotnet/AGENTS.md 第 13 节「异常安全摘要」）：<c>[LoggerMessage]</c> 方法不能有 Exception 类型的参数，
    /// 异常一律经 <c>SafeExceptionText.Of</c> 转成安全文本再传入。
    /// </summary>
    [Fact]
    public void LoggerMessagesTakeNoException()
    {
        const System.Reflection.BindingFlags all = System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic
            | System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.DeclaredOnly;
        var methods = ApplicationAssemblies
            .SelectMany(assembly => assembly.GetTypes())
            .SelectMany(type => type.GetMethods(all))
            .Where(method => method.IsDefined(typeof(Microsoft.Extensions.Logging.LoggerMessageAttribute), false))
            .ToArray();
        Assert.NotEmpty(methods);
        var offending = methods
            .Where(method => method.GetParameters().Any(parameter => typeof(Exception).IsAssignableFrom(parameter.ParameterType)))
            .Select(method => method.DeclaringType!.FullName + "." + method.Name)
            .ToArray();
        Assert.True(offending.Length == 0, "[LoggerMessage] 带了异常参数：" + string.Join(", ", offending));
    }

    /// <summary>
    /// 同上，管住直接调用：扫描四个程序集全部方法体（含 async 状态机、lambda 闭包）的 IL，不能调用 <c>LoggerExtensions</c> 带 Exception
    /// 参数的重载（<c>logger.LogError(exception, …)</c> 一类）。<c>[LoggerMessage]</c> 生成的代码经 <c>ILogger.Log</c> 传 null，不在此列。
    /// </summary>
    [Fact]
    public void NoLoggerExtensionCallTakesException()
    {
        const System.Reflection.BindingFlags all = System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic
            | System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.DeclaredOnly;
        var scanned = 0;
        var loggerCalls = 0;
        var offending = new List<string>();
        foreach (var type in ApplicationAssemblies.SelectMany(assembly => assembly.GetTypes()))
        {
            foreach (var method in type.GetMethods(all).Cast<System.Reflection.MethodBase>().Concat(type.GetConstructors(all)))
            {
                var il = method.GetMethodBody()?.GetILAsByteArray();
                if (il is null)
                {
                    continue;
                }
                scanned++;
                foreach (var callee in CalledMethods(type, method, il))
                {
                    if (callee.DeclaringType != typeof(Microsoft.Extensions.Logging.LoggerExtensions))
                    {
                        continue;
                    }
                    loggerCalls++;
                    if (callee.GetParameters().Any(parameter => typeof(Exception).IsAssignableFrom(parameter.ParameterType)))
                    {
                        offending.Add(type.FullName + "." + method.Name);
                    }
                }
            }
        }
        // 自检：确实扫到了方法体，也认得出 LoggerExtensions 的调用（Program.cs 的启动日志）
        Assert.True(scanned > 1000 && loggerCalls > 0, $"扫描到 {scanned} 个方法体、{loggerCalls} 处 LoggerExtensions 调用");
        Assert.True(offending.Count == 0, "直接把异常交给 ILogger：" + string.Join(", ", offending.Distinct()));
    }

    private static readonly System.Reflection.Assembly[] ApplicationAssemblies =
        [Framework, SystemModuleAssembly, InfraModuleAssembly, typeof(Program).Assembly];

    /// <summary>
    /// 方法体里 call、callvirt 的目标。按字节找操作码再解析其后的元数据令牌，解析不了的跳过（操作数里偶然出现的 0x28、0x6F 解析成
    /// 带 Exception 参数的 LoggerExtensions 方法的概率可以忽略）。
    /// </summary>
    private static IEnumerable<System.Reflection.MethodBase> CalledMethods(Type type, System.Reflection.MethodBase method, byte[] il)
    {
        var typeArguments = type.IsGenericType ? type.GetGenericArguments() : null;
        var methodArguments = method.IsGenericMethod ? method.GetGenericArguments() : null;
        for (var i = 0; i + 4 < il.Length; i++)
        {
            if (il[i] is not (0x28 or 0x6F))
            {
                continue;
            }
            var token = BitConverter.ToInt32(il, i + 1);
            if ((token >>> 24) is not (0x06 or 0x0A or 0x2B))
            {
                continue;
            }
            System.Reflection.MethodBase? callee;
            try
            {
                callee = type.Module.ResolveMethod(token, typeArguments, methodArguments);
            }
            catch (Exception exception) when (exception is ArgumentException or BadImageFormatException or TypeLoadException
                or MissingMethodException)
            {
                continue;
            }
            if (callee is not null)
            {
                yield return callee;
            }
        }
    }
}
