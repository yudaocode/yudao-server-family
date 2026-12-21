using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Xunit;

namespace Yudao.IntegrationTests;

/// <summary>
/// 注册与扫码登录（Java AuthController#register / createAuthQrcode / confirmAuthQrcode / qrcodeLogin，固定 9be291b8）：
/// 注册开关按 ConfigApi 读值（不看是否可见、值必须是 "true"）、匿名插入的 creator 为 SQL NULL、登录日志 100；
/// 二维码的 Redis 布局、等待、确认、只领取一次与登录日志 105。共用 E2E 见 test_auth_register_qrcode.py。
/// </summary>
public sealed class AuthRegisterQrcodeHttpTests(ServerFixture fixture)
{
    private const string Register = "/admin-api/system/auth/register";
    private const string CreateQrcode = "/admin-api/system/auth/create-qrcode";
    private const string ConfirmQrcode = "/admin-api/system/auth/confirm-qrcode";
    private const string QrcodeLogin = "/admin-api/system/auth/qrcode-login";
    private const string RegisterKey = "system.user.register-enabled";

    private Task<long> CountAsync(string sql, object parameters) => AdminSeed.ScalarAsync(fixture, sql, parameters);

    [Fact]
    public async Task RegisterInsertsUserLogsInAndRejectsDuplicate()
    {
        var tenant = await AdminSeed.CreateTenantAsync(fixture);
        var username = "itreg" + AdminSeed.Tag();
        var data = Http.AssertSuccess(await Http.PostAsync(fixture.Client, Register,
            new { username, nickname = "新同学", password = "pass1234" }, tenant));
        var userId = data.GetProperty("userId").GetInt64();
        Assert.Matches("^[0-9a-f]{32}$", data.GetProperty("accessToken").GetString()!);

        Assert.Equal(1L, await CountAsync(
            "SELECT COUNT(*) FROM system_users WHERE id = @userId AND username = @username AND nickname = '新同学' AND status = 0 " +
            "AND tenant_id = @tenant AND password LIKE '$2a$%' AND creator IS NULL", new { userId, username, tenant }));
        // 注册后签发令牌时更新登录 IP 与时间：匿名 updateById 把 updater 写为 NULL（同 e2e test_login_audit_fields_and_ip_width）
        Assert.Equal(1L, await CountAsync("SELECT COUNT(*) FROM system_users WHERE id = @userId AND updater IS NULL", new { userId }));
        Assert.Equal(1L, await CountAsync(
            "SELECT COUNT(*) FROM system_login_log WHERE tenant_id = @tenant AND username = @username AND log_type = 100 AND result = 0 " +
            "AND user_id = @userId", new { tenant, username, userId }));

        Http.AssertError(await Http.PostAsync(fixture.Client, Register, new { username, nickname = "n", password = "pass1234" }, tenant),
            1_002_003_000, "用户账号已经存在");
        Assert.Equal(1L, await CountAsync("SELECT COUNT(*) FROM system_users WHERE tenant_id = @tenant AND username = @username",
            new { tenant, username }));
    }

    [Fact]
    public async Task RegisterSwitchAndQuota()
    {
        var tenant = await AdminSeed.CreateTenantAsync(fixture);
        var username = "itoff" + AdminSeed.Tag();
        try
        {
            // 只有值恰好为 "true" 才开放（ObjUtil.notEqual），参数被删除时同样关闭
            foreach (var value in new[] { "false", "TRUE", "" })
            {
                await AdminSeed.ExecuteAsync(fixture, "UPDATE infra_config SET value = @value WHERE config_key = @key",
                    new { value, key = RegisterKey });
                Http.AssertError(await Http.PostAsync(fixture.Client, Register, new { username, nickname = "n", password = "pass1234" }, tenant),
                    1_002_003_011, "注册功能已关闭");
            }
            await AdminSeed.ExecuteAsync(fixture, "UPDATE infra_config SET value = 'true', deleted = b'1' WHERE config_key = @key",
                new { key = RegisterKey });
            Http.AssertError(await Http.PostAsync(fixture.Client, Register, new { username, nickname = "n", password = "pass1234" }, tenant),
                1_002_003_011, "注册功能已关闭");
        }
        finally
        {
            await AdminSeed.ExecuteAsync(fixture, "UPDATE infra_config SET value = 'true', deleted = b'0' WHERE config_key = @key",
                new { key = RegisterKey });
        }
        Assert.Equal(0L, await CountAsync("SELECT COUNT(*) FROM system_login_log WHERE tenant_id = @tenant AND username = @username",
            new { tenant, username }));

        // 租户账号额度：已满时报 1_002_003_008，不插入
        await AdminSeed.ExecuteAsync(fixture, "UPDATE system_tenant SET account_count = 0 WHERE id = @tenant", new { tenant });
        Http.AssertError(await Http.PostAsync(fixture.Client, Register, new { username, nickname = "n", password = "pass1234" }, tenant),
            1_002_003_008, "创建用户失败，原因：超过租户最大租户配额(0)！");
        Assert.Equal(0L, await CountAsync("SELECT COUNT(*) FROM system_users WHERE tenant_id = @tenant AND username = @username",
            new { tenant, username }));
    }

    [Fact]
    public async Task QrcodeConfirmAndClaimOnce()
    {
        var created = Http.AssertSuccess(await Http.PostAsync(fixture.Client, CreateQrcode));
        var qrcodeId = created.GetProperty("qrcodeId").GetString()!;
        var secret = created.GetProperty("secret").GetString()!;
        Assert.Matches("^[0-9a-f]{32}$", qrcodeId);
        Assert.Matches("^[0-9a-f]{32}$", secret);
        Assert.Equal(("YuDaoLogin:" + qrcodeId, 180), (created.GetProperty("qrContent").GetString(), created.GetProperty("expiresIn").GetInt32()));

        var redis = fixture.Redis.GetDatabase();
        var key = $"auth_qrcode:{qrcodeId}:1";
        var hash = (await redis.HashGetAllAsync(key)).ToDictionary(entry => entry.Name.ToString(), entry => entry.Value.ToString());
        var secretHash = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(secret)));
        Assert.Equal(new Dictionary<string, string> { ["status"] = "0", ["secretHash"] = secretHash }, hash);
        Assert.InRange((await redis.KeyTimeToLiveAsync(key))!.Value.TotalSeconds, 1, 180);

        // 等待确认：login 为 null；凭证不对报失效
        var waiting = Http.AssertSuccess(await Http.PostAsync(fixture.Client, QrcodeLogin, new { qrcodeId, secret }));
        Assert.Equal(0, waiting.GetProperty("status").GetInt32());
        Assert.Equal(JsonValueKind.Null, waiting.GetProperty("login").ValueKind);
        Http.AssertError(await Http.PostAsync(fixture.Client, QrcodeLogin, new { qrcodeId, secret = new string('0', 32) }),
            1_002_000_009, "二维码已失效或领取凭证不正确，请重新扫码");

        // 确认要求登录；同一用户可重复确认
        Http.AssertError(await Http.PostAsync(fixture.Client, ConfirmQrcode, new { qrcodeId }), 401, "账号未登录");
        var token = await AdminSeed.AdminTokenAsync(fixture);
        Assert.True(Http.AssertSuccess(await Http.PostAsync(fixture.Client, ConfirmQrcode, new { qrcodeId }, token: token)).GetBoolean());
        Assert.True(Http.AssertSuccess(await Http.PostAsync(fixture.Client, ConfirmQrcode, new { qrcodeId }, token: token)).GetBoolean());

        var logsBefore = await CountAsync("SELECT COUNT(*) FROM system_login_log WHERE tenant_id = 1 AND username = 'admin' AND log_type = 105",
            new { });
        var claimed = Http.AssertSuccess(await Http.PostAsync(fixture.Client, QrcodeLogin, new { qrcodeId, secret }));
        Assert.Equal(1, claimed.GetProperty("status").GetInt32());
        Assert.Equal(1, claimed.GetProperty("login").GetProperty("userId").GetInt64());
        Assert.Equal(logsBefore + 1, await CountAsync(
            "SELECT COUNT(*) FROM system_login_log WHERE tenant_id = 1 AND username = 'admin' AND log_type = 105", new { }));

        // 只能领取一次，领取后不能再确认
        Assert.False(await redis.KeyExistsAsync(key));
        Http.AssertError(await Http.PostAsync(fixture.Client, QrcodeLogin, new { qrcodeId, secret }),
            1_002_000_009, "二维码已失效或领取凭证不正确，请重新扫码");
        Http.AssertError(await Http.PostAsync(fixture.Client, ConfirmQrcode, new { qrcodeId }, token: token),
            1_002_000_009, "二维码已失效或领取凭证不正确，请重新扫码");
    }
}
