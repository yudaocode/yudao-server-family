using System.Net;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;
using Xunit;

namespace Yudao.IntegrationTests;

/// <summary>
/// Infra 文件配置与文件的 HTTP 契约，只验收 DB 与 LOCAL 存储。断言来源（Java 9be291b8）：FileConfigController、FileController、
/// FileConfigServiceImpl（新建的不是主配置、主配置不允许删除、测试上传）、FileServiceImpl（类型白名单、按日期生成路径、删除）、
/// DBFileClient、LocalFileClient、FileTypeUtils#writeAttachment、三张表的 @TenantIgnore。用例结束时把主配置恢复为种子的编号 22。
/// </summary>
public sealed class FileHttpTests(ServerFixture fixture)
{
    private const string DbClass = "cn.iocoder.yudao.module.infra.framework.file.core.client.db.DBFileClientConfig";
    private const string LocalClass = "cn.iocoder.yudao.module.infra.framework.file.core.client.local.LocalFileClientConfig";
    private const string Domain = "http://files.example.test";

    private static readonly byte[] Jpeg = [0xFF, 0xD8, 0xFF, 0xE0, 0x00, 0x10, (byte)'J', (byte)'F', (byte)'I', (byte)'F', 0x00, 1, 2, 3, 4, 5];

    private Task<JsonElement> ConfigAsync(HttpMethod method, string url, string token, object? json = null) =>
        AdminSeed.CallAsync(fixture, method, "/infra/file-config" + url, token, json);

    private Task<JsonElement> FileAsync(HttpMethod method, string url, string token, object? json = null) =>
        AdminSeed.CallAsync(fixture, method, "/infra/file" + url, token, json);

    private async Task<long> CreateDbConfigAsync(string token, string name) =>
        Http.AssertSuccess(await ConfigAsync(HttpMethod.Post, "/create", token,
            new { name, storage = 1, config = new { domain = Domain, extra = 1 }, remark = "it" })).GetInt64();

    private async Task RestoreMasterAsync() =>
        await AdminSeed.ExecuteAsync(fixture, "UPDATE infra_file_config SET master = b'0' WHERE deleted = 0; UPDATE infra_file_config SET master = b'1' WHERE id = 22");

    private async Task<JsonElement> UploadAsync(string token, byte[] content, string filename, string? directory = null)
    {
        using var form = new MultipartFormDataContent();
        var part = new ByteArrayContent(content);
        part.Headers.ContentType = new MediaTypeHeaderValue("application/octet-stream");
        // 只写 filename：Add(part, name, fileName) 会同时写 filename*，长文件名因此超过部分头 512 字节的上限
        part.Headers.ContentDisposition = new ContentDispositionHeaderValue("form-data") { Name = "file", FileName = filename };
        form.Add(part);
        if (directory is not null)
        {
            form.Add(new StringContent(directory), "directory");
        }
        return await Http.SendAsync(fixture.Client, HttpMethod.Post, "/admin-api/infra/file/upload", form, 1, token);
    }

    private async Task<HttpResponseMessage> DownloadAsync(HttpMethod method, string url)
    {
        using var request = new HttpRequestMessage(method, url);
        return await fixture.Client.SendAsync(request, Http.Ct);
    }

    private static string PathOf(string url) => url[Domain.Length..];

    /// <summary>服务端写出的原始头；GetValues 会按 System.Net.Http 的解析结果重新拼写（分号后补空格）。</summary>
    private static string RawDisposition(HttpResponseMessage response) =>
        response.Content.Headers.NonValidated["Content-Disposition"].ToString();

    [Fact]
    public async Task ConfigCrudKeepsClassAndFieldOrder()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var name = "it-file-" + AdminSeed.Tag();
        var id = await CreateDbConfigAsync(token, name);
        Assert.Equal("{\"@class\":\"" + DbClass + "\",\"domain\":\"" + Domain + "\"}",
            (await AdminSeed.ScalarTextAsync(fixture, "SELECT config FROM infra_file_config WHERE id = @id", new { id }))!);
        var got = Http.AssertSuccess(await ConfigAsync(HttpMethod.Get, $"/get?id={id}", token));
        Assert.Equal(["id", "name", "storage", "master", "config", "remark", "createTime"], got.EnumerateObject().Select(p => p.Name).ToArray());
        Assert.Equal(["@class", "domain"], got.GetProperty("config").EnumerateObject().Select(p => p.Name).ToArray());
        Assert.False(got.GetProperty("master").GetBoolean());

        // 修改：config 按库里原有的 storage 解析，请求里的 storage 照写；remark 为 null 不写
        Http.AssertSuccess(await ConfigAsync(HttpMethod.Put, "/update", token,
            new { id, name = name + "-2", storage = 1, config = new { domain = Domain + "/v2" } }));
        got = Http.AssertSuccess(await ConfigAsync(HttpMethod.Get, $"/get?id={id}", token));
        Assert.Equal((name + "-2", Domain + "/v2", "it"), (got.GetProperty("name").GetString(),
            got.GetProperty("config").GetProperty("domain").GetString(), got.GetProperty("remark").GetString()));
        var page = Http.AssertSuccess(await ConfigAsync(HttpMethod.Get, $"/page?pageNo=1&pageSize=10&storage=1&name={name}", token));
        Assert.Equal(1, page.GetProperty("total").GetInt64());

        // 校验：VO 的 NotNull、配置类的约束、未知的存储器与非对象的 config
        AdminSeed.AssertInvalid(await ConfigAsync(HttpMethod.Post, "/create", token, new { name, config = new { domain = Domain } }), "存储器不能为空");
        AdminSeed.AssertInvalid(await ConfigAsync(HttpMethod.Post, "/create", token, new { name, storage = 1, config = new { domain = "" } }),
            "domain 不能为空");
        AdminSeed.AssertInvalid(await ConfigAsync(HttpMethod.Post, "/create", token, new { name, storage = 10, config = new { domain = Domain } }),
            "基础路径不能为空");
        AdminSeed.AssertSystemError(await ConfigAsync(HttpMethod.Post, "/create", token, new { name, storage = 99, config = new { domain = Domain } }));
        Http.AssertError(await ConfigAsync(HttpMethod.Post, "/create", token, new { name, storage = 1, config = "x" }), 400, "请求参数类型错误:config");
        Http.AssertError(await ConfigAsync(HttpMethod.Put, "/update", token, new { id = 999_999_999, name, storage = 1, config = new { domain = Domain } }),
            1_001_006_000, "文件配置不存在");

        var explicitId = 900_000_000L + Random.Shared.Next(1_000_000);
        if (fixture.IsPostgres)
        {
            // PostgreSQL：Java FileConfigDO 为 @KeySequence("infra_file_config_seq")，插入前取序列值覆盖请求里的 id，同一编号再建照常成功
            var ids = new List<long>();
            foreach (var each in new[] { name, name + "-again" })
            {
                var created = Http.AssertSuccess(await ConfigAsync(HttpMethod.Post, "/create", token,
                    new { id = explicitId, name = each, storage = 1, config = new { domain = Domain } })).GetInt64();
                Assert.Equal(await AdminSeed.SequenceLastValueAsync(fixture, "infra_file_config"), created);
                Assert.Equal(each, Http.AssertSuccess(await ConfigAsync(HttpMethod.Get, $"/get?id={created}", token)).GetProperty("name").GetString());
                ids.Add(created);
            }
            Assert.Equal(ids[0] + 1, ids[1]);
            Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_file_config WHERE id = @explicitId", new { explicitId }));
            AdminSeed.Evidence($"infra_file_config explicit={explicitId} ids={ids[0]},{ids[1]}");
            return;
        }
        if (fixture.IsSqlServer)
        {
            // SQL Server 的自增列不接受请求编号（IDENTITY_INSERT 为 OFF）：系统异常、不写入
            AdminSeed.AssertSystemError(await ConfigAsync(HttpMethod.Post, "/create", token,
                new { id = explicitId, name, storage = 1, config = new { domain = Domain } }));
            Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_file_config WHERE id = @explicitId", new { explicitId }));
            return;
        }
        // MySQL：请求里的 id 照写
        Assert.Equal(explicitId, Http.AssertSuccess(await ConfigAsync(HttpMethod.Post, "/create", token,
            new { id = explicitId, name, storage = 1, config = new { domain = Domain } })).GetInt64());
    }

    [Fact]
    public async Task MasterSwitchAndDeleteProtection()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        try
        {
            var a = await CreateDbConfigAsync(token, "it-master-a-" + AdminSeed.Tag());
            var b = await CreateDbConfigAsync(token, "it-master-b-" + AdminSeed.Tag());
            Http.AssertSuccess(await ConfigAsync(HttpMethod.Put, $"/update-master?id={a}", token));
            Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_file_config WHERE deleted = 0 AND master = b'1'"));
            Http.AssertError(await ConfigAsync(HttpMethod.Delete, $"/delete?id={a}", token), 1_001_006_001,
                "该文件配置不允许删除，原因：它是主配置，删除会导致无法上传文件");
            Http.AssertError(await ConfigAsync(HttpMethod.Delete, $"/delete-list?ids={b},{a}", token), 1_001_006_001,
                "该文件配置不允许删除，原因：它是主配置，删除会导致无法上传文件");
            Http.AssertError(await ConfigAsync(HttpMethod.Put, "/update-master?id=999999999", token), 1_001_006_000, "文件配置不存在");
            Http.AssertError(await ConfigAsync(HttpMethod.Delete, "/delete?id=999999999", token), 1_001_006_000, "文件配置不存在");
            AdminSeed.AssertSystemError(await ConfigAsync(HttpMethod.Delete, "/delete-list?ids=", token));
            Http.AssertSuccess(await ConfigAsync(HttpMethod.Delete, $"/delete-list?ids={b},999999999", token));
            Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
                "SELECT COUNT(*) FROM infra_file_config WHERE id = @b AND deleted = 1 AND updater = '1'", new { b }));
            Assert.Equal(a, await AdminSeed.ScalarAsync(fixture, "SELECT id FROM infra_file_config WHERE deleted = 0 AND master = b'1'"));
        }
        finally
        {
            await RestoreMasterAsync();
        }
    }

    /// <summary>单删、批删照 Java 不锁其它配置行：另一个事务锁着别的配置时，照常完成。</summary>
    [Fact]
    public async Task DeleteDoesNotWaitForOtherConfigs()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var held = await CreateDbConfigAsync(token, "it-held-" + AdminSeed.Tag());
        var a = await CreateDbConfigAsync(token, "it-free-a-" + AdminSeed.Tag());
        var b = await CreateDbConfigAsync(token, "it-free-b-" + AdminSeed.Tag());
        await fixture.Db.InTransactionAsync(async tx =>
        {
            await tx.Ado.SqlQueryAsync<long>(fixture.IsSqlServer
                ? "SELECT id FROM infra_file_config WITH (UPDLOCK, ROWLOCK) WHERE id = @held"
                : "SELECT id FROM infra_file_config WHERE id = @held FOR UPDATE", new { held });
            foreach (var url in new[] { $"/delete?id={a}", $"/delete-list?ids={b}" })
            {
                Http.AssertSuccess(await ConfigAsync(HttpMethod.Delete, url, token).WaitAsync(TimeSpan.FromSeconds(30), Http.Ct));
            }
            return true;
        });
        Assert.Equal(2, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_file_config WHERE id IN (@a, @b) AND deleted = b'1'", new { a, b }));
    }

    [Fact]
    public async Task DbUploadDownloadDelete()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        try
        {
            var configId = await CreateDbConfigAsync(token, "it-db-" + AdminSeed.Tag());
            Http.AssertSuccess(await ConfigAsync(HttpMethod.Put, $"/update-master?id={configId}", token));
            var name = "图 " + AdminSeed.Tag() + ".jpg";
            var url = Http.AssertSuccess(await UploadAsync(token, Jpeg, name, "it/dir")).GetString()!;
            var date = fixture.Clock.Now().ToString("yyyyMMdd", System.Globalization.CultureInfo.InvariantCulture);
            var path = $"it/dir/{date}/{name}";
            Assert.Equal($"{Domain}/admin-api/infra/file/{configId}/get/it/dir/{date}/%E5%9B%BE%20{name[2..]}", url);
            Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
                "SELECT COUNT(*) FROM infra_file WHERE config_id = @configId AND path = @path AND type = 'image/jpeg' AND size = @size AND creator = '1'",
                new { configId, path, size = Jpeg.Length }));
            Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
                "SELECT COUNT(*) FROM infra_file_content WHERE config_id = @configId AND path = @path AND deleted = 0", new { configId, path }));

            // 下载：免登录、不带租户；HEAD 同样放行
            using (var response = await DownloadAsync(HttpMethod.Get, PathOf(url)))
            {
                Assert.Equal(HttpStatusCode.OK, response.StatusCode);
                Assert.Equal(Jpeg, await response.Content.ReadAsByteArrayAsync(Http.Ct));
                Assert.Equal("image/jpeg;charset=UTF-8", response.Content.Headers.ContentType!.ToString());
                Assert.StartsWith("inline;filename=", RawDisposition(response), StringComparison.Ordinal);
                Assert.Equal("nosniff", response.Headers.GetValues("X-Content-Type-Options").Single());
            }
            using (var head = await DownloadAsync(HttpMethod.Head, PathOf(url)))
            {
                Assert.Equal(HttpStatusCode.OK, head.StatusCode);
            }
            // 匿名的其它方法：路径放行后 405
            Http.AssertError(await Http.SendAsync(fixture.Client, HttpMethod.Post, PathOf(url), tenantId: null), 405,
                "请求方法不正确:Request method 'POST' is not supported");
            // 编码斜杠：Tomcat 在进入控制器前按 400 拒绝、空响应体；路径不合法、不存在、缺少路径
            using (var encodedSlash = await DownloadAsync(HttpMethod.Get, $"/admin-api/infra/file/{configId}/get/..%2Fx"))
            {
                Assert.Equal(HttpStatusCode.BadRequest, encodedSlash.StatusCode);
                Assert.Empty(await encodedSlash.Content.ReadAsByteArrayAsync(Http.Ct));
            }
            Http.AssertError(await Http.GetAsync(fixture.Client, $"/admin-api/infra/file/{configId}/get/C:/x", tenantId: null),
                1_001_003_003, "文件路径不正确");
            using (var missing = await DownloadAsync(HttpMethod.Get, $"/admin-api/infra/file/{configId}/get/none/{AdminSeed.Tag()}.jpg"))
            {
                Assert.Equal(HttpStatusCode.NotFound, missing.StatusCode);
                Assert.Empty(await missing.Content.ReadAsByteArrayAsync(Http.Ct));
            }
            AdminSeed.AssertSystemError(await Http.GetAsync(fixture.Client, $"/admin-api/infra/file/{configId}/get/", tenantId: null));

            var fileId = await AdminSeed.ScalarAsync(fixture, "SELECT id FROM infra_file WHERE config_id = @configId AND path = @path", new { configId, path });
            var got = Http.AssertSuccess(await FileAsync(HttpMethod.Get, $"/get?id={fileId}", token));
            Assert.Equal(["id", "configId", "path", "name", "url", "type", "size", "createTime"], got.EnumerateObject().Select(p => p.Name).ToArray());
            Http.AssertSuccess(await FileAsync(HttpMethod.Delete, $"/delete?id={fileId}", token));
            Assert.Equal(0, await AdminSeed.ScalarAsync(fixture,
                "SELECT COUNT(*) FROM infra_file_content WHERE config_id = @configId AND path = @path AND deleted = 0", new { configId, path }));
            using (var gone = await DownloadAsync(HttpMethod.Get, PathOf(url)))
            {
                Assert.Equal(HttpStatusCode.NotFound, gone.StatusCode);
            }
            Http.AssertError(await FileAsync(HttpMethod.Get, $"/get?id={fileId}", token), 1_001_003_001, "文件不存在");
        }
        finally
        {
            await RestoreMasterAsync();
        }
    }

    /// <summary>批量删除逐个校验路径、删内容：遇到不合法的路径即停，前面的内容已删、后面的不动，记录全部保留。</summary>
    [Fact]
    public async Task DeleteListStopsAtTheFirstInvalidPath()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        try
        {
            var configId = await CreateDbConfigAsync(token, "it-batch-" + AdminSeed.Tag());
            Http.AssertSuccess(await ConfigAsync(HttpMethod.Put, $"/update-master?id={configId}", token));
            var tag = AdminSeed.Tag();
            var ids = new List<long>();
            foreach (var name in new[] { "a", "b", "c" })
            {
                Http.AssertSuccess(await UploadAsync(token, Jpeg, $"{tag}-{name}.jpg"));
                ids.Add(await AdminSeed.ScalarAsync(fixture, "SELECT MAX(id) FROM infra_file WHERE config_id = @configId", new { configId }));
            }
            await AdminSeed.ExecuteAsync(fixture, "UPDATE infra_file SET path = '../b.jpg' WHERE id = @id", new { id = ids[1] });

            Http.AssertError(await FileAsync(HttpMethod.Delete, "/delete-list?ids=" + string.Join(",", ids), token), 1_001_003_003, "文件路径不正确");
            Assert.Equal((0L, 1L, 1L), (await ContentsAsync("a"), await ContentsAsync("b"), await ContentsAsync("c")));
            Assert.Equal(3, await RecordsAsync());

            // 内容已删的记录仍可删除
            Http.AssertSuccess(await FileAsync(HttpMethod.Delete, $"/delete-list?ids={ids[0]},{ids[2]}", token));
            Assert.Equal((0L, 1L, 0L), (await ContentsAsync("a"), await ContentsAsync("b"), await ContentsAsync("c")));
            Assert.Equal(1, await RecordsAsync());

            Task<long> ContentsAsync(string name) => AdminSeed.ScalarAsync(fixture,
                "SELECT COUNT(*) FROM infra_file_content WHERE config_id = @configId AND path LIKE @path AND deleted = 0",
                new { configId, path = $"%{tag}-{name}.jpg" });
            Task<long> RecordsAsync() => AdminSeed.ScalarAsync(fixture,
                "SELECT COUNT(*) FROM infra_file WHERE config_id = @configId AND deleted = 0", new { configId });
        }
        finally
        {
            await RestoreMasterAsync();
        }
    }

    /// <summary>
    /// 存储器报错时停在该文件，前面的内容已删，记录全部保留；单删同样保留记录。三张文件表不分租户，其它租户有权限的用户也能删除。
    /// </summary>
    [Fact]
    public async Task DeleteKeepsRecordsWhenTheStorageFails()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        try
        {
            var configId = await CreateDbConfigAsync(token, "it-broken-" + AdminSeed.Tag());
            Http.AssertSuccess(await ConfigAsync(HttpMethod.Put, $"/update-master?id={configId}", token));
            var ids = new List<long>();
            foreach (var name in new[] { "a", "b", "c" })
            {
                Http.AssertSuccess(await UploadAsync(token, Jpeg, name + ".jpg"));
                ids.Add(await AdminSeed.ScalarAsync(fixture, "SELECT MAX(id) FROM infra_file WHERE config_id = @configId", new { configId }));
            }
            // 第二个文件改到连不上的 FTP
            using var listener = new System.Net.Sockets.TcpListener(IPAddress.Loopback, 0);
            listener.Start();
            var port = ((IPEndPoint)listener.LocalEndpoint).Port;
            listener.Stop();
            var ftpId = Http.AssertSuccess(await ConfigAsync(HttpMethod.Post, "/create", token, new
            {
                name = "it-ftp-down",
                storage = 11,
                config = new { basePath = "/it", domain = Domain, host = "127.0.0.1", port, username = "it", password = "it", mode = "Passive" },
            })).GetInt64();
            await AdminSeed.ExecuteAsync(fixture, "UPDATE infra_file SET config_id = @ftpId WHERE id = @id", new { ftpId, id = ids[1] });

            AdminSeed.AssertSystemError(await FileAsync(HttpMethod.Delete, "/delete-list?ids=" + string.Join(",", ids), token));
            Assert.Equal((0L, 1L), (await ContentsAsync("a"), await ContentsAsync("c")));
            AdminSeed.AssertSystemError(await FileAsync(HttpMethod.Delete, $"/delete?id={ids[1]}", token));
            Assert.Equal(3, await AdminSeed.ScalarAsync(fixture, $"SELECT COUNT(*) FROM infra_file WHERE id IN ({string.Join(",", ids)}) AND deleted = 0"));

            var tenantId = await AdminSeed.CreateTenantAsync(fixture);
            var (_, _, other) = await AdminSeed.GrantedUserAsync(fixture, tenantId, ["infra:file:delete"]);
            Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Delete, $"/infra/file/delete?id={ids[2]}", other, null, tenantId));
            Assert.Equal(0, await ContentsAsync("c"));

            Task<long> ContentsAsync(string name) => AdminSeed.ScalarAsync(fixture,
                "SELECT COUNT(*) FROM infra_file_content WHERE config_id = @configId AND path LIKE @path AND deleted = 0",
                new { configId, path = $"%/{name}.jpg" });
        }
        finally
        {
            await RestoreMasterAsync();
        }
    }

    /// <summary>
    /// 先写内容再登记：infra_file 的列超宽时登记失败，内容行留在库里，没有记录。文件名 304 个字符，超过 name 的 256；
    /// SQL Server 的 name 是 512，上传部分头也只有 512 字节，改用 250 个汉字的目录，编码后让 url 超过 2048。
    /// </summary>
    [Fact]
    public async Task UploadKeepsContentWhenTheRecordFails()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        try
        {
            var configId = await CreateDbConfigAsync(token, "it-long-" + AdminSeed.Tag());
            Http.AssertSuccess(await ConfigAsync(HttpMethod.Put, $"/update-master?id={configId}", token));
            var directory = fixture.IsSqlServer ? new string('目', 250) : null;
            AdminSeed.AssertSystemError(await UploadAsync(token, Jpeg, new string('a', 300) + ".jpg", directory));
            Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
                "SELECT COUNT(*) FROM infra_file_content WHERE config_id = @configId AND deleted = 0", new { configId }));
            Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_file WHERE config_id = @configId", new { configId }));
        }
        finally
        {
            await RestoreMasterAsync();
        }
    }

    [Fact]
    public async Task UploadValidation()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        try
        {
            var configId = await CreateDbConfigAsync(token, "it-validate-" + AdminSeed.Tag());
            Http.AssertSuccess(await ConfigAsync(HttpMethod.Put, $"/update-master?id={configId}", token));
            AdminSeed.AssertInvalid(await Http.SendAsync(fixture.Client, HttpMethod.Post, "/admin-api/infra/file/upload",
                new MultipartFormDataContent { { new StringContent("x"), "directory" } }, 1, token), "文件附件不能为空");
            AdminSeed.AssertInvalid(await UploadAsync(token, Jpeg, "a.jpg", "../x"), "文件目录不正确");
            Http.AssertError(await UploadAsync(token, [], "a.jpg"), 1_001_003_002, "文件为空");
            Http.AssertError(await UploadAsync(token, Encoding.UTF8.GetBytes("MZ"), "a.exe"), 1_001_003_004, "不支持的文件类型");
            // 图片扩展名与内容不一致
            Http.AssertError(await UploadAsync(token, Jpeg, "a.png"), 1_001_003_004, "不支持的文件类型");
            Http.AssertError(await UploadAsync(token, Jpeg, "a/b.jpg"), 1_001_003_003, "文件路径不正确");
            // 单个部分超过 16 MiB
            Http.AssertError(await UploadAsync(token, new byte[16 * 1024 * 1024 + 1], "big.bin"), 400, "上传文件过大，请调整后重试");
            // 预签名：DB 存储器不支持（Java UnsupportedOperationException）
            AdminSeed.AssertSystemError(await FileAsync(HttpMethod.Get, "/presigned-url?name=a.jpg", token));
            Http.AssertError(await FileAsync(HttpMethod.Get, "/presigned-url?name=a.jpg&directory=..", token), 1_001_003_003, "文件路径不正确");
        }
        finally
        {
            await RestoreMasterAsync();
        }
    }

    /// <summary>FileClientFactoryImpl 不移除客户端：配置删除后，本进程用过的仍能下载、删除文件，没用过的按系统异常。</summary>
    [Fact]
    public async Task UsedClientSurvivesConfigDelete()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        try
        {
            var configId = await CreateDbConfigAsync(token, "it-used-" + AdminSeed.Tag());
            Http.AssertSuccess(await ConfigAsync(HttpMethod.Put, $"/update-master?id={configId}", token));
            var url = Http.AssertSuccess(await UploadAsync(token, Jpeg, "a.jpg")).GetString()!;
            await RestoreMasterAsync();
            Http.AssertSuccess(await ConfigAsync(HttpMethod.Delete, $"/delete?id={configId}", token));

            using (var response = await DownloadAsync(HttpMethod.Get, PathOf(url)))
            {
                Assert.Equal(HttpStatusCode.OK, response.StatusCode);
                Assert.Equal(Jpeg, await response.Content.ReadAsByteArrayAsync(Http.Ct));
            }
            var fileId = await AdminSeed.ScalarAsync(fixture, "SELECT id FROM infra_file WHERE config_id = @configId", new { configId });
            Http.AssertSuccess(await FileAsync(HttpMethod.Delete, $"/delete?id={fileId}", token));
            using (var gone = await DownloadAsync(HttpMethod.Get, PathOf(url)))
            {
                Assert.Equal(HttpStatusCode.NotFound, gone.StatusCode);
            }
            Http.AssertError(await ConfigAsync(HttpMethod.Get, $"/test?id={configId}", token), 1_001_006_000, "文件配置不存在");

            var unused = await CreateDbConfigAsync(token, "it-unused-" + AdminSeed.Tag());
            Http.AssertSuccess(await ConfigAsync(HttpMethod.Delete, $"/delete?id={unused}", token));
            AdminSeed.AssertSystemError(await Http.GetAsync(fixture.Client, $"/admin-api/infra/file/{unused}/get/a.jpg", tenantId: null));
        }
        finally
        {
            await RestoreMasterAsync();
        }
    }

    /// <summary>
    /// 只改 storage 时用过的客户端仍是原存储器；之后按新类型保存配置，DB 仍能读取、删除，上传写入内容后报错。没用过的配置只改 storage 后，
    /// 存储器与配置类型不一致，按系统异常。
    /// </summary>
    [Fact]
    public async Task UsedClientKeepsItsStorage()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        try
        {
            var configId = await CreateDbConfigAsync(token, "it-storage-" + AdminSeed.Tag());
            Http.AssertSuccess(await ConfigAsync(HttpMethod.Put, $"/update-master?id={configId}", token));
            var url = Http.AssertSuccess(await UploadAsync(token, Jpeg, "a.jpg")).GetString()!;

            await UpdateAsync(configId, new { domain = Domain + "/v2" });
            Assert.Equal(10, await AdminSeed.ScalarAsync(fixture, "SELECT storage FROM infra_file_config WHERE id = @configId", new { configId }));
            await AssertReadableAsync(url);
            Assert.StartsWith(Domain + "/v2/admin-api/", Http.AssertSuccess(await UploadAsync(token, Jpeg, "b.jpg")).GetString()!, StringComparison.Ordinal);
            Assert.Equal((2L, 2L), (await CountAsync("infra_file_content"), await CountAsync("infra_file")));

            await UpdateAsync(configId, new { basePath = "/it-not-used", domain = Domain });
            await AssertReadableAsync(url);
            AdminSeed.AssertSystemError(await UploadAsync(token, Jpeg, "c.jpg"));
            Assert.Equal((3L, 2L), (await CountAsync("infra_file_content"), await CountAsync("infra_file")));
            var fileId = await AdminSeed.ScalarAsync(fixture, "SELECT MIN(id) FROM infra_file WHERE config_id = @configId", new { configId });
            Http.AssertSuccess(await FileAsync(HttpMethod.Delete, $"/delete?id={fileId}", token));
            Assert.Equal((2L, 1L), (await CountAsync("infra_file_content"), await CountAsync("infra_file")));

            var unused = await CreateDbConfigAsync(token, "it-unused-" + AdminSeed.Tag());
            await UpdateAsync(unused, new { domain = Domain });
            AdminSeed.AssertSystemError(await Http.GetAsync(fixture.Client, $"/admin-api/infra/file/{unused}/get/a.jpg", tenantId: null));

            async Task UpdateAsync(long id, object config) =>
                Http.AssertSuccess(await ConfigAsync(HttpMethod.Put, "/update", token, new { id, name = "it-storage", storage = 10, config }));
            async Task AssertReadableAsync(string fileUrl)
            {
                using var response = await DownloadAsync(HttpMethod.Get, PathOf(fileUrl));
                Assert.Equal(Jpeg, await response.Content.ReadAsByteArrayAsync(Http.Ct));
            }
            Task<long> CountAsync(string table) => AdminSeed.ScalarAsync(fixture,
                $"SELECT COUNT(*) FROM {table} WHERE config_id = @configId AND deleted = 0", new { configId });
        }
        finally
        {
            await RestoreMasterAsync();
        }
    }

    [Fact]
    public async Task LocalStorageAndTestUpload()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var basePath = Path.Combine(Path.GetTempPath(), "yudao-it-local-" + AdminSeed.Tag());
        try
        {
            var configId = Http.AssertSuccess(await ConfigAsync(HttpMethod.Post, "/create", token,
                new { name = "it-local", storage = 10, config = new { basePath, domain = Domain } })).GetInt64();
            Assert.Equal("{\"@class\":\"" + LocalClass + "\",\"basePath\":" + JsonSerializer.Serialize(basePath) + ",\"domain\":\"" + Domain + "\"}",
                await AdminSeed.ScalarTextAsync(fixture, "SELECT config FROM infra_file_config WHERE id = @configId", new { configId }));
            Http.AssertSuccess(await ConfigAsync(HttpMethod.Put, $"/update-master?id={configId}", token));
            var url = Http.AssertSuccess(await UploadAsync(token, Encoding.UTF8.GetBytes("hello"), "a.txt")).GetString()!;
            var date = fixture.Clock.Now().ToString("yyyyMMdd", System.Globalization.CultureInfo.InvariantCulture);
            var disk = Path.Combine(basePath, date, "a.txt");
            Assert.Equal("hello", await System.IO.File.ReadAllTextAsync(disk, Http.Ct));
            // 同路径覆盖、不留临时文件
            Http.AssertSuccess(await UploadAsync(token, Encoding.UTF8.GetBytes("world"), "a.txt"));
            Assert.Equal("world", await System.IO.File.ReadAllTextAsync(disk, Http.Ct));
            Assert.Equal(["a.txt"], Directory.GetFiles(Path.Combine(basePath, date)).Select(Path.GetFileName).ToArray());
            using (var response = await DownloadAsync(HttpMethod.Get, PathOf(url)))
            {
                Assert.Equal("world", await response.Content.ReadAsStringAsync(Http.Ct));
                Assert.Equal("attachment;filename=\"a.txt\";filename*=UTF-8''a.txt", RawDisposition(response));
            }
            // 同路径每次上传都登记一条记录（Java createFile 照插）：两条一起批删
            Assert.Equal(2, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_file WHERE config_id = @configId AND deleted = 0",
                new { configId }));
            var ids = await AdminSeed.ScalarTextAsync(fixture,
                "SELECT GROUP_CONCAT(id ORDER BY id) FROM infra_file WHERE config_id = @configId AND deleted = 0", new { configId });
            Http.AssertSuccess(await FileAsync(HttpMethod.Delete, $"/delete-list?ids={ids}", token));
            Assert.False(System.IO.File.Exists(disk));

            // 测试上传：写到 public/{uuid}.jpg，不登记 infra_file
            var testUrl = Http.AssertSuccess(await ConfigAsync(HttpMethod.Get, $"/test?id={configId}", token)).GetString()!;
            Assert.Matches($"^{Domain}/admin-api/infra/file/{configId}/get/public/[0-9a-f]{{32}}\\.jpg$", testUrl);
            Assert.True(System.IO.File.Exists(Path.Combine(basePath, testUrl[(testUrl.IndexOf("/get/", StringComparison.Ordinal) + 5)..])));
            Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_file WHERE config_id = @configId AND deleted = 0",
                new { configId }));
        }
        finally
        {
            await RestoreMasterAsync();
            if (Directory.Exists(basePath))
            {
                Directory.Delete(basePath, recursive: true);
            }
        }
    }

    [Fact]
    public async Task CreateRecordAndPermissions()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var tag = AdminSeed.Tag();
        // 编号的 JSON 形式随值而定（Java NumberSerializer）：MySQL 种子的 infra_file 自增从 2125185328793284743 起、超出 JS 安全整数，输出字符串；
        // PostgreSQL 照 Java FileDO 的 @KeySequence("infra_file_seq") 从序列取号（根 SQL 从 1 开始），安全范围内输出数字；
        // SQL Server 的自增起点随种子数据，只核对两处形式一致
        var created = Http.AssertSuccess(await FileAsync(HttpMethod.Post, "/create", token, new
        {
            configId = 22,
            path = $"it/{tag}.png",
            name = $"{tag}.png",
            url = $"https://cdn.example.test/it/{tag}.png?sign=secret#f",
            size = 10,
            type = "text/html",
        }));
        var id = AdminSeed.AssertJavaLong(created);
        if (fixture.IsPostgres)
        {
            Assert.Equal(await AdminSeed.SequenceLastValueAsync(fixture, "infra_file"), id);
        }
        else if (!fixture.IsSqlServer)
        {
            Assert.Equal(JsonValueKind.String, created.ValueKind);
        }
        var got = Http.AssertSuccess(await FileAsync(HttpMethod.Get, $"/get?id={id}", token));
        Assert.Equal(id, AdminSeed.AssertJavaLong(got.GetProperty("id")));
        Assert.Equal(created.ValueKind, got.GetProperty("id").ValueKind);
        AdminSeed.Evidence($"infra_file id={id} json={created.ValueKind}");
        Assert.Equal(($"https://cdn.example.test/it/{tag}.png", "image/png"), (got.GetProperty("url").GetString(), got.GetProperty("type").GetString()));
        Http.AssertError(await FileAsync(HttpMethod.Post, "/create", token,
            new { configId = 22, path = $"it/{tag}.png", name = $"{tag}.jpg", url = "u", size = 1 }), 1_001_003_004, "不支持的文件类型");
        AdminSeed.AssertInvalid(await FileAsync(HttpMethod.Post, "/create", token, new { configId = 22, path = "a.png", name = "a.png", size = 1 }),
            "文件 URL不能为空");
        var page = Http.AssertSuccess(await FileAsync(HttpMethod.Get, $"/page?pageNo=1&pageSize=10&path={tag}&type=png", token));
        Assert.Equal(1, page.GetProperty("total").GetInt64());

        // 没有权限的用户、匿名
        var tenantId = await AdminSeed.CreateTenantAsync(fixture);
        var (_, _, plain) = await AdminSeed.GrantedUserAsync(fixture, tenantId, []);
        Http.AssertError(await AdminSeed.CallAsync(fixture, HttpMethod.Get, $"/infra/file/get?id={id}", plain, null, tenantId), 403, "没有该操作权限");
        Http.AssertError(await AdminSeed.CallAsync(fixture, HttpMethod.Get, "/infra/file-config/page", plain, null, tenantId), 403, "没有该操作权限");
        Http.AssertError(await Http.GetAsync(fixture.Client, "/admin-api/infra/file/page"), 401, "账号未登录");
        // HEAD：GET 接口同样接受；@PermitAll 不覆盖 HEAD，匿名按未登录（Spring Security 的 permitAll 只登记了 GET）
        using var anonymousHead = new HttpRequestMessage(HttpMethod.Head, "/admin-api/system/tenant/get-id-by-name?name=x");
        anonymousHead.Headers.Add("tenant-id", "1");
        using var headResponse = await fixture.Client.SendAsync(anonymousHead, Http.Ct);
        Assert.Contains("\"code\":401", await headResponse.Content.ReadAsStringAsync(Http.Ct), StringComparison.Ordinal);
        using var anonymousGet = new HttpRequestMessage(HttpMethod.Get, "/admin-api/system/tenant/get-id-by-name?name=x");
        using var getResponse = await fixture.Client.SendAsync(anonymousGet, Http.Ct);
        Assert.Contains("\"code\":0", await getResponse.Content.ReadAsStringAsync(Http.Ct), StringComparison.Ordinal);
    }
}
