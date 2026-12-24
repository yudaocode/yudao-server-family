using System.Data;
using System.Globalization;
using System.Linq.Expressions;
using SqlSugar;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Common.Validation;
using Yudao.Framework.DataPermission;
using Yudao.Framework.Db;
using Yudao.Framework.OperateLog;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.Infra.Api;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Dept;
using Yudao.Module.System.Dict;
using Yudao.Module.System.Enums;
using Yudao.Module.System.OAuth2;
using Yudao.Module.System.Permission;
using Yudao.Module.System.Permission.Role;
using Yudao.Module.System.Post;

namespace Yudao.Module.System.User;

/// <summary>
/// 用户管理与个人中心，对应 Java AdminUserServiceImpl 的管理部分、UserController、UserProfileController。
/// system_users 受部门数据权限约束（dept_id、id 列）；唯一性与部门、岗位校验忽略数据权限（DataPermissionUtils.executeIgnore）。
/// 创建、更新、删除、重置密码在提交后写操作日志（「SYSTEM 用户」）；禁用、删除用户在 READ COMMITTED 事务里吊销其令牌，提交后清缓存。
/// </summary>
public interface IUserService
{
    Task<long> CreateUserAsync(TenantScope tenant, DataPermissionScope dataScope, OperateLogRequest operation, UserSaveReqVO request);

    Task UpdateUserAsync(TenantScope tenant, DataPermissionScope dataScope, OperateLogRequest operation, UserSaveReqVO request);

    Task DeleteUserAsync(TenantScope tenant, DataPermissionScope dataScope, OperateLogRequest operation, long id);

    /// <summary>
    /// AdminUserServiceImpl#deleteUserList：先按顺序逐个校验不是管理员，再按编号升序去重删除，只吊销实际删除的用户的令牌；没有操作日志。
    /// ids 含 null 成员时 Java 校验通过（null 没有角色）、删除之后在 processUserDeleted(null) 的 @CacheEvict 上因缓存键为 null 抛异常，
    /// 整体回滚，这里在删除前按系统异常返回。
    /// </summary>
    Task DeleteUserListAsync(TenantScope tenant, DataPermissionScope dataScope, long? operatorId, LongList ids);

    Task UpdateUserPasswordAsync(TenantScope tenant, DataPermissionScope dataScope, OperateLogRequest operation, long id, string password);

    Task UpdateUserStatusAsync(TenantScope tenant, DataPermissionScope dataScope, long? operatorId, long id, int status);

    /// <summary>
    /// AdminUserServiceImpl#importUserList（READ COMMITTED，整个导入一个事务）：逐行校验、新增或更新，失败行收集原因；
    /// 列表为空报 1_002_003_004，初始密码为空报 1_002_003_009；系统异常整体回滚。
    /// </summary>
    Task<UserImportRespVO> ImportUserListAsync(TenantScope tenant, DataPermissionScope dataScope, long? operatorId,
        IReadOnlyList<UserImportExcelVO> importUsers, bool updateSupport);

    Task<PageResult<UserRespVO>> GetUserPageAsync(TenantScope tenant, DataPermissionScope dataScope, UserPageReqVO request);

    Task<IReadOnlyList<UserRespVO>> GetUserListAsync(TenantScope tenant, DataPermissionScope dataScope, LongList ids);

    /// <summary>开启的用户，可按部门筛选（UserController#getSimpleUserList）。</summary>
    Task<IReadOnlyList<UserSimpleRespVO>> GetSimpleUserListAsync(TenantScope tenant, DataPermissionScope dataScope, long? deptId);

    Task<UserRespVO?> GetUserAsync(TenantScope tenant, DataPermissionScope dataScope, long id);

    Task<UserSimpleRespVO?> GetSimpleUserAsync(TenantScope tenant, DataPermissionScope dataScope, long id);

    /// <summary>昵称为空白时返回空列表，否则去掉首尾空白后模糊匹配（UserController#getSimpleUserListByNickname）。</summary>
    Task<IReadOnlyList<UserSimpleRespVO>> GetSimpleUserListByNicknameAsync(TenantScope tenant, DataPermissionScope dataScope, string nickname);

    /// <summary>UserProfileController#getUserProfile（@DataPermission(enable = false)）。</summary>
    Task<UserProfileRespVO> GetUserProfileAsync(TenantScope tenant, long userId);

    /// <summary>OAuth2UserController#getUserInfo：用户、部门受数据权限约束。</summary>
    Task<OAuth2UserInfoRespVO> GetOAuth2UserInfoAsync(TenantScope tenant, DataPermissionScope dataScope, long userId);

    Task UpdateUserProfileAsync(TenantScope tenant, DataPermissionScope dataScope, long userId, UserProfileUpdateReqVO request);

    Task UpdateUserProfilePasswordAsync(TenantScope tenant, DataPermissionScope dataScope, long userId, UserProfileUpdatePasswordReqVO request);
}

/// <summary>
/// <see cref="IUserService"/> 的实现。账号、手机、邮箱查重照 Java selectOne，多行按系统异常；Java 昵称、头像变化时发出的 AdminUserProfileUpdateMessage 这里没有订阅方，不发送。
/// </summary>
internal sealed class UserService(
    DbFactory dbFactory,
    DeptService deptService,
    PostService postService,
    PostRepository postRepository,
    PermissionRepository permissionRepository,
    OAuth2TokenService tokenService,
    OperateLogDispatcher operateLogs,
    IConfigApi configApi,
    AppClock clock) : IUserService
{
    internal const string LogType = "SYSTEM 用户";

    /// <summary>AdminUserServiceImpl.USER_REGISTER_ENABLED_KEY：值必须正好是 "true" 才允许注册。</summary>
    internal const string UserRegisterEnabledKey = "system.user.register-enabled";

    /// <summary>AdminUserServiceImpl.USER_INIT_PASSWORD_KEY。</summary>
    internal const string UserInitPasswordKey = "system.user.init-password";

    private static readonly DataPermissionScope RegisterIgnore =
        DataPermissionScope.Ignore("AdminUserServiceImpl#registerUser 免登录，数据权限规则没有登录用户不生效");

    /// <summary>DictTypeConstants.USER_SEX。</summary>
    private const string DictTypeUserSex = "system_user_sex";

    /// <summary>BCryptPasswordEncoder(yudao.security.password-encoder-length = 4)。</summary>
    private static readonly PasswordEncoder Encoder = new();

    private static readonly DataPermissionScope ValidateIgnore =
        DataPermissionScope.Ignore("AdminUserServiceImpl#validateUserForCreateOrUpdate DataPermissionUtils.executeIgnore");

    private static readonly DataPermissionScope ProfileIgnore =
        DataPermissionScope.Ignore("UserProfileController#getUserProfile @DataPermission(enable = false)");

    // ---------- 管理 ----------

    public async Task<long> CreateUserAsync(TenantScope tenant, DataPermissionScope dataScope, OperateLogRequest operation, UserSaveReqVO request)
    {
        var (id, record) = await dbFactory.InTransactionAsync(tx => CreateUserAsync(tx, tenant, dataScope, operation.UserId, request))
            .ConfigureAwait(false);
        await DispatchAsync(tenant, operation, record).ConfigureAwait(false);
        return id;
    }

    /// <summary>
    /// AdminUserServiceImpl#createUser：在调用方事务里校验账号额度（受数据权限约束的计数）与唯一性、部门、岗位，插入用户及其岗位，
    /// 返回编号与「创建用户」操作日志（昵称为空串时没有日志）。创建租户时由 TenantService 在新租户里调用。
    /// </summary>
    internal async Task<(long Id, OperateLogRecord? Record)> CreateUserAsync(ISqlSugarClient tx, TenantScope tenant, DataPermissionScope dataScope,
        long? operatorId, UserSaveReqVO request)
    {
        await ValidateAccountCountAsync(tx, tenant, dataScope).ConfigureAwait(false);
        await ValidateUserForCreateOrUpdateAsync(tx, tenant, null, request).ConfigureAwait(false);
        // 请求带 id 时跳过了密码必填校验：Java BCrypt 编码 null 抛异常；nickname 列 NOT NULL，插入 null 失败
        var password = request.Password ?? throw new InvalidOperationException("密码为 null（Java BCryptPasswordEncoder#encode 抛异常）");
        var nickname = request.Nickname ?? throw new InvalidOperationException("system_users.nickname 不能为 null");
        var postIds = PostIdsOf(request);
        var row = new AdminUserDO
        {
            Id = request.Id ?? 0,
            TenantId = tenant.InsertId,
            Username = request.Username!,
            Password = Encoder.Encode(password),
            Nickname = nickname,
            Remark = request.Remark,
            DeptId = request.DeptId,
            PostIds = postIds is null ? null : JsonLongSet.Format(postIds),
            Email = request.Email,
            Mobile = request.Mobile,
            Sex = request.Sex,
            Avatar = request.Avatar,
            Status = CommonStatus.Enable,
        };
        var now = clock.Now();
        var userId = await tx.InsertAsync(row, now, operatorId, request.Id).ConfigureAwait(false);
        foreach (var postId in postIds ?? [])
        {
            await tx.InsertAsync(new UserPostDO { UserId = userId, PostId = postId, TenantId = tenant.InsertId }, now, operatorId)
                .ConfigureAwait(false);
        }
        return (userId, Record("创建用户", userId, nickname, $"创建了用户【{nickname}】"));
    }

    /// <summary>
    /// AdminUserServiceImpl#registerUser（没有事务）：注册开关（ConfigApi 读参数，不看是否可见）的值不是 "true" 时报 1_002_003_011 →
    /// 租户账号额度 → 账号唯一（手机、邮箱、部门、岗位都为 null，跳过）→ 以开启状态插入（BeanUtils 只带账号、昵称，密码 BCrypt 编码，
    /// 匿名注册时创建人、更新人填充 SQL NULL，其余列取默认值），没有操作日志。
    /// </summary>
    internal async Task<AdminUserDO> RegisterUserAsync(TenantScope tenant, long? operatorId, string username, string nickname, string password)
    {
        if (await configApi.GetConfigValueByKeyAsync(UserRegisterEnabledKey).ConfigureAwait(false) != "true")
        {
            throw ServiceException.Of(ErrorCodeConstants.UserRegisterDisabled);
        }
        var db = dbFactory.Create();
        await ValidateAccountCountAsync(db, tenant, RegisterIgnore).ConfigureAwait(false);
        await ValidateUserForCreateOrUpdateAsync(db, tenant, null, new UserSaveReqVO { Username = username }).ConfigureAwait(false);
        var row = new AdminUserDO
        {
            TenantId = tenant.InsertId,
            Username = username,
            Password = Encoder.Encode(password),
            Nickname = nickname,
            Status = CommonStatus.Enable,
        };
        row.Id = await db.InsertWithNullAuditAsync(row, clock.Now(), operatorId).ConfigureAwait(false);
        return row;
    }

    /// <summary>
    /// AdminUserServiceImpl#updateUser：不改密码；只写非 null 的字段（更新受数据权限约束，范围外的用户不更新但照常成功）；用户岗位按请求
    /// 增删（postIds 为 null 时清空关联表，不改 post_ids 列）；提交后写带字段差异的操作日志。
    /// </summary>
    public async Task UpdateUserAsync(TenantScope tenant, DataPermissionScope dataScope, OperateLogRequest operation, UserSaveReqVO request)
    {
        request.Password = null;
        var record = await dbFactory.InTransactionAsync<OperateLogRecord?>(async tx =>
        {
            var old = await ValidateUserForCreateOrUpdateAsync(tx, tenant, request.Id, request).ConfigureAwait(false);
            if (request.Id is not { } id || old is null)
            {
                // id 为 null：updateById 不更新任何行；岗位按 user_id = NULL 查不到已有的行，每次都全部插入，插入时省略为 null 的 user_id，
                // 落到列的默认值 0。之后昵称或头像不为 null 时 publishUserProfileUpdatedIfChanged 读修改前用户的字段 NPE，连同岗位回滚。不记日志
                var insertTime = clock.Now();
                foreach (var postId in PostIdsOf(request) ?? [])
                {
                    await tx.InsertAsync(new UserPostDO { UserId = 0, PostId = postId, TenantId = tenant.InsertId }, insertTime, operation.UserId)
                        .ConfigureAwait(false);
                }
                if (request.Nickname is not null || request.Avatar is not null)
                {
                    throw new InvalidOperationException("修改用户的 id 为 null（Java 读取修改前的用户 NPE）");
                }
                return null;
            }
            var postIds = PostIdsOf(request);
            var update = UpdateQuery(tx, tenant, dataScope);
            if (request.Username is { } username)
            {
                update = update.SetColumns(it => it.Username == username);
            }
            if (request.Nickname is { } nickname)
            {
                update = update.SetColumns(it => it.Nickname == nickname);
            }
            if (request.Remark is { } remark)
            {
                update = update.SetColumns(it => it.Remark == remark);
            }
            if (request.DeptId is { } deptId)
            {
                update = update.SetColumns(it => it.DeptId == deptId);
            }
            if (postIds is not null)
            {
                var text = JsonLongSet.Format(postIds);
                update = update.SetColumns(it => it.PostIds == text);
            }
            if (request.Email is { } email)
            {
                update = update.SetColumns(it => it.Email == email);
            }
            if (request.Mobile is { } mobile)
            {
                update = update.SetColumns(it => it.Mobile == mobile);
            }
            if (request.Sex is { } sex)
            {
                update = update.SetColumns(it => it.Sex == sex);
            }
            if (request.Avatar is { } avatar)
            {
                update = update.SetColumns(it => it.Avatar == avatar);
            }
            var now = clock.Now();
            // 数据范围外（用户已存在，带数据权限的 UPDATE 没匹配到行）时，Java AdminUserServiceImpl.java:169-171 的 updateById 不更新主行，
            // 但 updateUserPost 是独立的关联表读写（不受数据权限约束）照常改岗位，操作日志照常记；这里同样不看 UPDATE 的行数
            // （e2e test_binding_regressions.UserRelationBoundaryTest.test_out_of_scope_update_changes_posts_not_row）
            _ = await update.UpdateFill(now, operation.UserId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
            await UpdateUserPostAsync(tx, tenant, operation.UserId, id, postIds ?? [], now).ConfigureAwait(false);
            var diff = await UserDiffAsync(tx, tenant, dataScope, old, request).ConfigureAwait(false);
            return Record("更新用户", id, old.Nickname + diff, $"更新了用户【{old.Nickname}】: {diff}");
        }).ConfigureAwait(false);
        await DispatchAsync(tenant, operation, record).ConfigureAwait(false);
    }

    public async Task DeleteUserAsync(TenantScope tenant, DataPermissionScope dataScope, OperateLogRequest operation, long id)
    {
        var (record, removed) = await dbFactory.InTransactionAsync(async tx =>
        {
            var user = await ValidateUserExistsAsync(tx, tenant, dataScope, id).ConfigureAwait(false);
            await ValidateUserNotAdminAsync(tx, tenant, id, ErrorCodeConstants.UserAdminNotAllowDelete).ConfigureAwait(false);
            var deleted = await UpdateQuery(tx, tenant, dataScope).Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operation.UserId)
                .ConfigureAwait(false);
            List<string> tokens = deleted > 0
                ? await tokenService.RemoveAdminUserTokensAsync(tx, tenant, [id], operation.UserId).ConfigureAwait(false)
                : [];
            await ProcessUserDeletedAsync(tx, tenant, id).ConfigureAwait(false);
            return (Record("删除用户", id, user.Nickname, $"删除了用户【{user.Nickname}】"), tokens);
        }, IsolationLevel.ReadCommitted).ConfigureAwait(false);
        await tokenService.UncacheAfterCommitAsync(removed).ConfigureAwait(false);
        await DispatchAsync(tenant, operation, record).ConfigureAwait(false);
    }

    public async Task DeleteUserListAsync(TenantScope tenant, DataPermissionScope dataScope, long? operatorId, LongList ids)
    {
        var removed = await dbFactory.InTransactionAsync(async tx =>
        {
            foreach (var id in ids.Values)
            {
                await ValidateUserNotAdminAsync(tx, tenant, id, ErrorCodeConstants.UserAdminNotAllowDelete).ConfigureAwait(false);
            }
            if (ids.HasNull)
            {
                throw new InvalidOperationException("批量删除用户的编号含 null（Java @CacheEvict 缓存键为 null）");
            }
            var now = clock.Now();
            var deletedIds = new List<long>();
            foreach (var id in ids.Values.Distinct().Order())
            {
                if (await UpdateQuery(tx, tenant, dataScope).Where(it => it.Id == id).MarkDeletedAsync(now, operatorId).ConfigureAwait(false) > 0)
                {
                    deletedIds.Add(id);
                }
            }
            var tokens = await tokenService.RemoveAdminUserTokensAsync(tx, tenant, deletedIds, operatorId).ConfigureAwait(false);
            // Java 对请求里的全部编号清理用户角色、岗位；数据范围外没删到的用户这里不清（安全收紧，见差异记录）
            foreach (var id in deletedIds)
            {
                await ProcessUserDeletedAsync(tx, tenant, id).ConfigureAwait(false);
            }
            return tokens;
        }, IsolationLevel.ReadCommitted).ConfigureAwait(false);
        await tokenService.UncacheAfterCommitAsync(removed).ConfigureAwait(false);
    }

    /// <summary>AdminUserServiceImpl#updateUserPassword(id, password)：没有事务；不吊销令牌；写「重置用户密码」操作日志。</summary>
    public async Task UpdateUserPasswordAsync(TenantScope tenant, DataPermissionScope dataScope, OperateLogRequest operation, long id, string password)
    {
        var db = dbFactory.Create();
        var user = await ValidateUserExistsAsync(db, tenant, dataScope, id).ConfigureAwait(false);
        var encoded = Encoder.Encode(password);
        await UpdateQuery(db, tenant, dataScope).SetColumns(it => it.Password == encoded).UpdateFill(clock.Now(), operation.UserId)
            .Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
        await DispatchAsync(tenant, operation, Record("重置用户密码", id, user.Nickname, $"重置了用户【{user.Nickname}】的密码")).ConfigureAwait(false);
    }

    /// <summary>
    /// AdminUserServiceImpl#updateUserPassword(id, password) 在调用方事务里执行（短信找回密码的 @Transactional）：校验用户存在后更新密码，返回
    /// 「重置用户密码」操作日志，由调用方提交后经 <see cref="DispatchOperateLogAsync"/> 写入。
    /// </summary>
    internal async Task<OperateLogRecord?> UpdateUserPasswordAsync(ISqlSugarClient tx, TenantScope tenant, DataPermissionScope dataScope,
        long? operatorId, long id, string password)
    {
        var user = await ValidateUserExistsAsync(tx, tenant, dataScope, id).ConfigureAwait(false);
        var encoded = Encoder.Encode(password);
        await UpdateQuery(tx, tenant, dataScope).SetColumns(it => it.Password == encoded).UpdateFill(clock.Now(), operatorId)
            .Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
        return Record("重置用户密码", id, user.Nickname, $"重置了用户【{user.Nickname}】的密码");
    }

    /// <summary>事务提交后写操作日志（匿名请求不写）。</summary>
    internal Task DispatchOperateLogAsync(TenantScope tenant, OperateLogRequest operation, OperateLogRecord? record) =>
        DispatchAsync(tenant, operation, record);

    /// <summary>
    /// AdminUserServiceImpl#updateUserStatus（READ COMMITTED）：禁用时校验不是管理员；更新匹配到用户行（MySQL 默认按匹配行计数，状态本来就是
    /// 禁用的请求同样匹配）且为禁用时，在同一事务里吊销该用户的令牌，提交后清缓存。UPDATE 持有用户行写锁，锁序先于令牌行。
    /// </summary>
    public async Task UpdateUserStatusAsync(TenantScope tenant, DataPermissionScope dataScope, long? operatorId, long id, int status)
    {
        var disable = status == CommonStatus.Disable;
        var removed = await dbFactory.InTransactionAsync(async tx =>
        {
            await ValidateUserExistsAsync(tx, tenant, dataScope, id).ConfigureAwait(false);
            if (disable)
            {
                await ValidateUserNotAdminAsync(tx, tenant, id, ErrorCodeConstants.UserAdminNotAllowDisable).ConfigureAwait(false);
            }
            var updated = await UpdateQuery(tx, tenant, dataScope).SetColumns(it => it.Status == status).UpdateFill(clock.Now(), operatorId)
                .Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
            if (updated == 0 || !disable)
            {
                return new List<string>();
            }
            return await tokenService.RemoveAdminUserTokensAsync(tx, tenant, [id], operatorId).ConfigureAwait(false);
        }, IsolationLevel.ReadCommitted).ConfigureAwait(false);
        await tokenService.UncacheAfterCommitAsync(removed).ConfigureAwait(false);
    }

    /// <summary>
    /// AdminUserServiceImpl#importUserList：校验（属性约束收集全部违规，key 为用户名，空白时为「第 N 行」，N 数的是读到的数据行）→
    /// 手机、邮箱查重与部门校验（用户名为空，不查账号）→ 按用户名（受数据权限约束）查：不存在直接插入（不检查账号额度、不查岗位，
    /// 初始密码、空岗位），存在且不允许更新报「用户账号已经存在」，允许更新时禁用要先校验不是管理员，再按非 null 字段更新。
    /// 更新匹配到行且为禁用的用户在同一事务里吊销令牌，提交后清缓存；没有操作日志。
    /// </summary>
    public async Task<UserImportRespVO> ImportUserListAsync(TenantScope tenant, DataPermissionScope dataScope, long? operatorId,
        IReadOnlyList<UserImportExcelVO> importUsers, bool updateSupport)
    {
        if (importUsers.Count == 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.UserImportListIsEmpty);
        }
        var initPassword = await configApi.GetConfigValueByKeyAsync(UserInitPasswordKey).ConfigureAwait(false);
        if (string.IsNullOrEmpty(initPassword))
        {
            throw ServiceException.Of(ErrorCodeConstants.UserImportInitPassword);
        }
        var (response, removed) = await dbFactory.InTransactionAsync(async tx =>
        {
            var result = new UserImportRespVO { CreateUsernames = [], UpdateUsernames = [], FailureUsernames = new Dictionary<string, string>() };
            var disabledUserIds = new List<long>();
            var index = 0;
            foreach (var importUser in importUsers)
            {
                index++;
                var violations = BeanValidator.Validate(new UserSaveReqVO
                {
                    Username = importUser.Username,
                    Nickname = importUser.Nickname,
                    DeptId = importUser.DeptId,
                    Email = importUser.Email,
                    Mobile = importUser.Mobile,
                    Sex = importUser.Sex,
                    Password = initPassword,
                });
                if (violations is not null)
                {
                    result.FailureUsernames[StringUtils.IsBlank(importUser.Username) ? $"第 {index} 行" : importUser.Username!] = violations;
                    continue;
                }
                try
                {
                    await ValidateUserForCreateOrUpdateAsync(tx, tenant, null,
                        new UserSaveReqVO { Mobile = importUser.Mobile, Email = importUser.Email, DeptId = importUser.DeptId }).ConfigureAwait(false);
                }
                catch (ServiceException exception)
                {
                    result.FailureUsernames[importUser.Username!] = exception.Message;
                    continue;
                }
                var username = importUser.Username!;
                // AdminUserMapper#selectByUsername 是 selectOne：多行按系统异常，整批回滚
                var exist = await Query(tx, tenant, dataScope).Where(it => it.Username == username).OrderBy(it => it.Id)
                    .SelectOneAsync("用户账号").ConfigureAwait(false);
                if (exist is null)
                {
                    var row = new AdminUserDO
                    {
                        TenantId = tenant.InsertId,
                        Username = username,
                        Password = Encoder.Encode(initPassword),
                        Nickname = importUser.Nickname ?? throw new InvalidOperationException("system_users.nickname 不能为 null"),
                        DeptId = importUser.DeptId,
                        PostIds = JsonLongSet.Format(new List<long>()),
                        Email = importUser.Email,
                        Mobile = importUser.Mobile,
                        Sex = importUser.Sex,
                        Status = importUser.Status ?? CommonStatus.Enable,
                    };
                    await tx.InsertAsync(row, clock.Now(), operatorId).ConfigureAwait(false);
                    result.CreateUsernames.Add(username);
                    continue;
                }
                if (!updateSupport)
                {
                    result.FailureUsernames[username] = ErrorCodeConstants.UserUsernameExists.Msg;
                    continue;
                }
                var disable = importUser.Status == CommonStatus.Disable;
                if (disable)
                {
                    try
                    {
                        await ValidateUserNotAdminAsync(tx, tenant, exist.Id, ErrorCodeConstants.UserAdminNotAllowDisable).ConfigureAwait(false);
                    }
                    catch (ServiceException exception)
                    {
                        result.FailureUsernames[username] = exception.Message;
                        continue;
                    }
                }
                var update = UpdateQuery(tx, tenant, dataScope);
                if (importUser.Nickname is { } nickname)
                {
                    update = update.SetColumns(it => it.Nickname == nickname);
                }
                if (importUser.DeptId is { } deptId)
                {
                    update = update.SetColumns(it => it.DeptId == deptId);
                }
                if (importUser.Email is { } email)
                {
                    update = update.SetColumns(it => it.Email == email);
                }
                if (importUser.Mobile is { } mobile)
                {
                    update = update.SetColumns(it => it.Mobile == mobile);
                }
                if (importUser.Sex is { } sex)
                {
                    update = update.SetColumns(it => it.Sex == sex);
                }
                if (importUser.Status is { } status)
                {
                    update = update.SetColumns(it => it.Status == status);
                }
                var existId = exist.Id;
                var updated = await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == existId).ExecuteCommandAsync()
                    .ConfigureAwait(false);
                if (updated > 0 && disable && !disabledUserIds.Contains(existId))
                {
                    disabledUserIds.Add(existId);
                }
                result.UpdateUsernames.Add(username);
            }
            var tokens = await tokenService.RemoveAdminUserTokensAsync(tx, tenant, disabledUserIds, operatorId).ConfigureAwait(false);
            return (result, tokens);
        }, IsolationLevel.ReadCommitted).ConfigureAwait(false);
        await tokenService.UncacheAfterCommitAsync(removed).ConfigureAwait(false);
        return response;
    }

    /// <summary>
    /// AdminUserServiceImpl#getUserPage：按角色筛选时先取角色的用户（没有时直接返回空页）；按部门筛选时包含子部门（逐层查询受数据权限约束）；
    /// AdminUserMapper#selectPage 按 id 倒序。
    /// </summary>
    public async Task<PageResult<UserRespVO>> GetUserPageAsync(TenantScope tenant, DataPermissionScope dataScope, UserPageReqVO request)
    {
        var db = dbFactory.Create();
        List<long>? userIds = null;
        if (request.RoleId is { } roleId)
        {
            userIds = (await db.TenantQueryable<UserRoleDO>(tenant).Where(it => it.RoleId == roleId).OrderBy(it => it.Id)
                .Select(it => it.UserId).ToListAsync().ConfigureAwait(false)).Distinct().ToList();
            if (userIds.Count == 0)
            {
                return new PageResult<UserRespVO>([], 0);
            }
        }
        List<long>? deptIds = null;
        if (request.DeptId is { } deptId)
        {
            deptIds = await deptService.GetChildDeptIdListAsync(tenant, dataScope, deptId).ConfigureAwait(false);
            deptIds.Add(deptId);
        }
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        var page = await PageQueries.SelectPageAsync(
            () => Query(db, tenant, dataScope)
                .WhereIF(StringUtils.HasText(request.Username), it => it.Username.Contains(request.Username!))
                .WhereIF(StringUtils.HasText(request.Mobile), it => it.Mobile!.Contains(request.Mobile!))
                .WhereIF(request.Status is not null, it => it.Status == request.Status)
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end)
                .WhereIF(deptIds is not null, it => deptIds!.Contains(it.DeptId!.Value))
                .WhereIF(userIds is not null, it => userIds!.Contains(it.Id)),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        if (page.List.Count == 0)
        {
            return new PageResult<UserRespVO>([], page.Total);
        }
        var depts = await DeptMapAsync(db, tenant, dataScope, page.List).ConfigureAwait(false);
        return page.Map(row => UserRespVO.Of(row, depts));
    }

    /// <summary>AdminUserServiceImpl#getUserList(ids)：null 成员按 IN (NULL) 匹配不到行。</summary>
    public async Task<IReadOnlyList<UserRespVO>> GetUserListAsync(TenantScope tenant, DataPermissionScope dataScope, LongList ids)
    {
        if (ids.Values.Count == 0)
        {
            return [];
        }
        var db = dbFactory.Create();
        var list = ids.Values.Distinct().ToList();
        var rows = await Query(db, tenant, dataScope).Where(it => list.Contains(it.Id)).OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false);
        if (rows.Count == 0)
        {
            return [];
        }
        var depts = await DeptMapAsync(db, tenant, dataScope, rows).ConfigureAwait(false);
        return rows.Select(row => UserRespVO.Of(row, depts)).ToList();
    }

    /// <summary>AdminUserMapper#selectListByStatusAndDeptId。</summary>
    public async Task<IReadOnlyList<UserSimpleRespVO>> GetSimpleUserListAsync(TenantScope tenant, DataPermissionScope dataScope, long? deptId)
    {
        var db = dbFactory.Create();
        var rows = await Query(db, tenant, dataScope).Where(it => it.Status == CommonStatus.Enable)
            .WhereIF(deptId is not null, it => it.DeptId == deptId).OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false);
        var depts = await DeptMapAsync(db, tenant, dataScope, rows).ConfigureAwait(false);
        return rows.Select(row => UserSimpleRespVO.Of(row, depts)).ToList();
    }

    public async Task<UserRespVO?> GetUserAsync(TenantScope tenant, DataPermissionScope dataScope, long id)
    {
        var db = dbFactory.Create();
        var row = await SelectFirstAsync(db, tenant, dataScope, it => it.Id == id).ConfigureAwait(false);
        return row is null ? null : UserRespVO.Of(row, await DeptMapAsync(db, tenant, dataScope, [row]).ConfigureAwait(false));
    }

    public async Task<UserSimpleRespVO?> GetSimpleUserAsync(TenantScope tenant, DataPermissionScope dataScope, long id)
    {
        var db = dbFactory.Create();
        var row = await SelectFirstAsync(db, tenant, dataScope, it => it.Id == id).ConfigureAwait(false);
        return row is null ? null : UserSimpleRespVO.Of(row, await DeptMapAsync(db, tenant, dataScope, [row]).ConfigureAwait(false));
    }

    public async Task<IReadOnlyList<UserSimpleRespVO>> GetSimpleUserListByNicknameAsync(TenantScope tenant, DataPermissionScope dataScope, string nickname)
    {
        if (StringUtils.IsBlank(nickname))
        {
            return [];
        }
        var keyword = StringUtils.Trim(nickname);
        var db = dbFactory.Create();
        var rows = await Query(db, tenant, dataScope).Where(it => it.Nickname.Contains(keyword)).OrderBy(it => it.Id).ToListAsync()
            .ConfigureAwait(false);
        var depts = await DeptMapAsync(db, tenant, dataScope, rows).ConfigureAwait(false);
        return rows.Select(row => UserSimpleRespVO.Of(row, depts)).ToList();
    }

    // ---------- 个人中心 ----------

    /// <summary>
    /// 角色按用户角色编号的 Java HashSet 顺序取（RoleServiceImpl#getRoleListFromCache，查不到的跳过，不看状态）；部门、岗位不受数据权限
    /// 约束；没有岗位时 posts 为 null。取不到登录用户时 Java NPE，按系统异常。
    /// </summary>
    public async Task<UserProfileRespVO> GetUserProfileAsync(TenantScope tenant, long userId)
    {
        var db = dbFactory.Create();
        var user = await SelectFirstAsync(db, tenant, ProfileIgnore, it => it.Id == userId).ConfigureAwait(false)
            ?? throw new InvalidOperationException("个人中心取不到登录用户（Java NPE）");
        var roleIds = HashSetUtils.Order(await permissionRepository.SelectUserRoleIdsAsync(db, tenant, userId).ConfigureAwait(false));
        var roles = (await permissionRepository.SelectRolesByIdsAsync(db, tenant, roleIds).ConfigureAwait(false)).ToDictionary(role => role.Id);
        DeptSimpleRespVO? dept = null;
        if (user.DeptId is { } deptId)
        {
            var found = await deptService.GetDeptListAsync(db, tenant, ProfileIgnore, [deptId]).ConfigureAwait(false);
            dept = found.Count == 0 ? null : DeptSimpleRespVO.Of(found[0]);
        }
        IReadOnlyList<PostSimpleRespVO>? posts = null;
        if (JsonLongSet.Parse(user.PostIds) is { Count: > 0 } postIds)
        {
            posts = (await postRepository.SelectListAsync(db, tenant, postIds.Distinct().ToList(), null).ConfigureAwait(false))
                .Select(PostSimpleRespVO.Of).ToList();
        }
        return new UserProfileRespVO
        {
            Id = user.Id,
            Username = user.Username,
            Nickname = user.Nickname,
            Email = user.Email,
            Mobile = user.Mobile,
            Sex = user.Sex,
            Avatar = user.Avatar,
            LoginIp = user.LoginIp,
            LoginDate = user.LoginDate,
            CreateTime = user.CreateTime,
            Roles = roleIds.Where(roles.ContainsKey).Select(id => RoleSimpleRespVO.Of(roles[id])).ToList(),
            Dept = dept,
            Posts = posts,
        };
    }

    /// <summary>客户端模式的令牌没有对应用户，Java NPE，按系统异常。</summary>
    public async Task<OAuth2UserInfoRespVO> GetOAuth2UserInfoAsync(TenantScope tenant, DataPermissionScope dataScope, long userId)
    {
        var db = dbFactory.Create();
        var user = await SelectFirstAsync(db, tenant, dataScope, it => it.Id == userId).ConfigureAwait(false)
            ?? throw new InvalidOperationException("OAuth2 令牌没有对应的用户（Java NPE）");
        OAuth2UserRefRespVO? dept = null;
        if (user.DeptId is { } deptId)
        {
            var found = await deptService.GetDeptListAsync(db, tenant, dataScope, [deptId]).ConfigureAwait(false);
            dept = found.Count == 0 ? null : new OAuth2UserRefRespVO(found[0].Id, found[0].Name);
        }
        IReadOnlyList<OAuth2UserRefRespVO>? posts = null;
        if (JsonLongSet.Parse(user.PostIds) is { Count: > 0 } postIds)
        {
            posts = (await postRepository.SelectListAsync(db, tenant, postIds.Distinct().ToList(), null).ConfigureAwait(false))
                .Select(post => new OAuth2UserRefRespVO(post.Id, post.Name)).ToList();
        }
        return new OAuth2UserInfoRespVO
        {
            Id = user.Id,
            Username = user.Username,
            Nickname = user.Nickname,
            Email = user.Email,
            Mobile = user.Mobile,
            Sex = user.Sex,
            Avatar = user.Avatar,
            Dept = dept,
            Posts = posts,
        };
    }

    /// <summary>AdminUserServiceImpl#updateUserProfile：没有事务；存在性、邮箱与手机号唯一性、更新都受数据权限约束。</summary>
    public async Task UpdateUserProfileAsync(TenantScope tenant, DataPermissionScope dataScope, long userId, UserProfileUpdateReqVO request)
    {
        var db = dbFactory.Create();
        await ValidateUserExistsAsync(db, tenant, dataScope, userId).ConfigureAwait(false);
        await ValidateUniqueAsync(db, tenant, dataScope, userId, it => it.Email == request.Email, request.Email, ErrorCodeConstants.UserEmailExists)
            .ConfigureAwait(false);
        await ValidateUniqueAsync(db, tenant, dataScope, userId, it => it.Mobile == request.Mobile, request.Mobile, ErrorCodeConstants.UserMobileExists)
            .ConfigureAwait(false);
        var update = UpdateQuery(db, tenant, dataScope);
        if (request.Nickname is { } nickname)
        {
            update = update.SetColumns(it => it.Nickname == nickname);
        }
        if (request.Email is { } email)
        {
            update = update.SetColumns(it => it.Email == email);
        }
        if (request.Mobile is { } mobile)
        {
            update = update.SetColumns(it => it.Mobile == mobile);
        }
        if (request.Sex is { } sex)
        {
            update = update.SetColumns(it => it.Sex == sex);
        }
        if (request.Avatar is { } avatar)
        {
            update = update.SetColumns(it => it.Avatar == avatar);
        }
        await update.UpdateFill(clock.Now(), userId).Where(it => it.Id == userId).ExecuteCommandAsync().ConfigureAwait(false);
    }

    /// <summary>AdminUserServiceImpl#updateUserPassword(id, reqVO)：校验旧密码后更新（受数据权限约束）。</summary>
    public async Task UpdateUserProfilePasswordAsync(TenantScope tenant, DataPermissionScope dataScope, long userId, UserProfileUpdatePasswordReqVO request)
    {
        var db = dbFactory.Create();
        var user = await ValidateUserExistsAsync(db, tenant, dataScope, userId).ConfigureAwait(false);
        if (!PasswordEncoder.Matches(request.OldPassword, user.Password))
        {
            throw ServiceException.Of(ErrorCodeConstants.UserPasswordFailed);
        }
        var encoded = Encoder.Encode(request.NewPassword!);
        await UpdateQuery(db, tenant, dataScope).SetColumns(it => it.Password == encoded).UpdateFill(clock.Now(), userId)
            .Where(it => it.Id == userId).ExecuteCommandAsync().ConfigureAwait(false);
    }

    // ---------- 校验与辅助 ----------

    /// <summary>
    /// TenantServiceImpl#handleTenantInfo + userMapper.selectCount()：租户内（受数据权限约束的）用户数达到账号额度时拒绝。
    /// 租户行不存在时 Java NPE，按系统异常。
    /// </summary>
    private static async Task ValidateAccountCountAsync(ISqlSugarClient tx, TenantScope tenant, DataPermissionScope dataScope)
    {
        var tenantId = tenant.Id;
        var rows = await tx.QueryableNoTenant<TenantDO>().Where(it => it.Id == tenantId).Take(1).ToListAsync().ConfigureAwait(false);
        var row = rows.Count == 0 ? throw new InvalidOperationException("当前租户不存在（Java handleTenantInfo NPE）") : rows[0];
        var count = await Query(tx, tenant, dataScope).CountAsync().ConfigureAwait(false);
        if (count >= row.AccountCount)
        {
            throw ServiceException.Of(ErrorCodeConstants.UserCountMax, row.AccountCount);
        }
    }

    /// <summary>
    /// AdminUserServiceImpl#validateUserForCreateOrUpdate（忽略数据权限）：用户存在、账号/手机/邮箱唯一（空白跳过）、部门存在且开启、
    /// 岗位存在且开启（按 Java HashSet 顺序报第一个问题，null 成员排第一，报「当前岗位不存在」）。
    /// </summary>
    private async Task<AdminUserDO?> ValidateUserForCreateOrUpdateAsync(ISqlSugarClient tx, TenantScope tenant, long? id, UserSaveReqVO request)
    {
        AdminUserDO? old = null;
        if (id is { } value)
        {
            old = await ValidateUserExistsAsync(tx, tenant, ValidateIgnore, value).ConfigureAwait(false);
        }
        await ValidateUniqueAsync(tx, tenant, ValidateIgnore, id, it => it.Username == request.Username, request.Username,
            ErrorCodeConstants.UserUsernameExists).ConfigureAwait(false);
        await ValidateUniqueAsync(tx, tenant, ValidateIgnore, id, it => it.Mobile == request.Mobile, request.Mobile,
            ErrorCodeConstants.UserMobileExists).ConfigureAwait(false);
        await ValidateUniqueAsync(tx, tenant, ValidateIgnore, id, it => it.Email == request.Email, request.Email,
            ErrorCodeConstants.UserEmailExists).ConfigureAwait(false);
        if (request.DeptId is { } deptId)
        {
            await deptService.ValidateDeptListAsync(tx, tenant, ValidateIgnore, [deptId]).ConfigureAwait(false);
        }
        if (request.PostIds is { } postIds)
        {
            if (postIds.Any(postId => postId is null))
            {
                throw ServiceException.Of(ErrorCodeConstants.PostNotFound);
            }
            await postService.ValidatePostListAsync(tx, tenant, HashSetUtils.Order(postIds.Select(postId => postId!.Value))).ConfigureAwait(false);
        }
        return old;
    }

    /// <summary>
    /// validateUsernameUnique、validateMobileUnique、validateEmailUnique：StrUtil.isBlank 时跳过；AdminUserMapper#selectByUsername、
    /// selectByMobile、selectByEmail 是 selectOne，多行按系统异常。
    /// </summary>
    private static async Task ValidateUniqueAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope, long? id,
        Expression<Func<AdminUserDO, bool>> where, string? value, ErrorCode errorCode)
    {
        if (StringUtils.IsBlank(value))
        {
            return;
        }
        var found = await Query(db, tenant, dataScope).Where(where).OrderBy(it => it.Id).SelectOneAsync("用户账号、手机号或邮箱")
            .ConfigureAwait(false);
        if (found is not null && (id is null || found.Id != id))
        {
            throw ServiceException.Of(errorCode);
        }
    }

    private static async Task<AdminUserDO> ValidateUserExistsAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope, long id) =>
        await SelectFirstAsync(db, tenant, dataScope, it => it.Id == id).ConfigureAwait(false)
        ?? throw ServiceException.Of(ErrorCodeConstants.UserNotExists);

    /// <summary>AdminUserServiceImpl#validateUserNotAdmin：用户有超级管理员或租户管理员角色（不看角色状态）时拒绝。</summary>
    private async Task ValidateUserNotAdminAsync(ISqlSugarClient tx, TenantScope tenant, long id, ErrorCode errorCode)
    {
        var roleIds = (await permissionRepository.SelectUserRoleIdsAsync(tx, tenant, id).ConfigureAwait(false)).Distinct().ToList();
        if (roleIds.Count == 0)
        {
            return;
        }
        var roles = await permissionRepository.SelectRolesByIdsAsync(tx, tenant, roleIds).ConfigureAwait(false);
        if (roles.Any(role => role.Code is RoleCode.SuperAdmin or RoleCode.TenantAdmin))
        {
            throw ServiceException.Of(errorCode);
        }
    }

    /// <summary>
    /// AdminUserServiceImpl#updateUserPost：按差集新增（insertBatch，补审计字段）、删除（delete(Wrapper)）用户岗位；不受数据权限约束。
    /// </summary>
    private static async Task UpdateUserPostAsync(ISqlSugarClient tx, TenantScope tenant, long? operatorId, long userId, IReadOnlyList<long> postIds,
        DateTime now)
    {
        var current = HashSetUtils.Order(await tx.TenantQueryable<UserPostDO>(tenant).Where(it => it.UserId == userId).OrderBy(it => it.Id)
            .Select(it => it.PostId).ToListAsync().ConfigureAwait(false));
        var wanted = HashSetUtils.Order(postIds);
        foreach (var postId in wanted.Except(current))
        {
            await tx.InsertAsync(new UserPostDO { UserId = userId, PostId = postId, TenantId = tenant.InsertId }, now, operatorId)
                .ConfigureAwait(false);
        }
        var removed = current.Except(wanted).ToList();
        if (removed.Count > 0)
        {
            await tx.TenantUpdateable<UserPostDO>(tenant).Where(it => it.UserId == userId && removed.Contains(it.PostId))
                .MarkDeletedWithoutFillAsync().ConfigureAwait(false);
        }
    }

    /// <summary>PermissionServiceImpl#processUserDeleted + UserPostMapper#deleteByUserId（delete(Wrapper)，不补更新人）。</summary>
    private static async Task ProcessUserDeletedAsync(ISqlSugarClient tx, TenantScope tenant, long userId)
    {
        await tx.TenantUpdateable<UserRoleDO>(tenant).Where(it => it.UserId == userId).MarkDeletedWithoutFillAsync().ConfigureAwait(false);
        await tx.TenantUpdateable<UserPostDO>(tenant).Where(it => it.UserId == userId).MarkDeletedWithoutFillAsync().ConfigureAwait(false);
    }

    /// <summary>
    /// UserSaveReqVO 上 @DiffLogField 字段的差异：部门显示部门名（DeptParseFunction，受数据权限约束，查不到为空串），岗位显示岗位名
    /// （PostParseFunction），性别显示字典标签（SexParseFunction，查不到为空串）。
    /// </summary>
    private async Task<string> UserDiffAsync(ISqlSugarClient tx, TenantScope tenant, DataPermissionScope dataScope, AdminUserDO old, UserSaveReqVO request)
    {
        async Task<string> DeptNameAsync(long? id)
        {
            if (id is not { } value)
            {
                return "";
            }
            var rows = await deptService.GetDeptListAsync(tx, tenant, dataScope, [value]).ConfigureAwait(false);
            return rows.Count == 0 ? "" : rows[0].Name;
        }
        async Task<string> PostNameAsync(long id) => (await postRepository.SelectByIdAsync(tx, tenant, id).ConfigureAwait(false))?.Name ?? "";
        async Task<string> SexLabelAsync(string? value) =>
            string.IsNullOrEmpty(value) ? "" : await DictDataService.ParseDictDataLabelAsync(tx, DictTypeUserSex, value).ConfigureAwait(false) ?? "";

        var oldPosts = HashSetUtils.Order(JsonLongSet.Parse(old.PostIds) ?? []);
        var newPosts = HashSetUtils.Order(request.PostIds?.Select(id => id!.Value) ?? []);
        var added = new List<string>();
        foreach (var id in newPosts.Except(oldPosts))
        {
            added.Add(await PostNameAsync(id).ConfigureAwait(false));
        }
        var removed = new List<string>();
        foreach (var id in oldPosts.Except(newPosts))
        {
            removed.Add(await PostNameAsync(id).ConfigureAwait(false));
        }
        var oldSex = Text(old.Sex);
        var newSex = Text(request.Sex);
        return new OperateLogDiff()
            .Scalar("username", "用户账号", old.Username, request.Username)
            .Scalar("nickname", "用户昵称", old.Nickname, request.Nickname)
            .Scalar("remark", "备注", old.Remark, request.Remark)
            .ScalarShown("deptId", "部门", Text(old.DeptId), Text(request.DeptId),
                await DeptNameAsync(old.DeptId).ConfigureAwait(false), await DeptNameAsync(request.DeptId).ConfigureAwait(false))
            .Set("postIds", "岗位", added, removed)
            .Scalar("email", "用户邮箱", old.Email, request.Email)
            .Scalar("mobile", "手机号码", old.Mobile, request.Mobile)
            .ScalarShown("sex", "用户性别", oldSex, newSex,
                await SexLabelAsync(oldSex).ConfigureAwait(false), await SexLabelAsync(newSex).ConfigureAwait(false))
            .Scalar("avatar", "用户头像", old.Avatar, request.Avatar)
            .ToString();
    }

    /// <summary>用户的部门（DeptService#getDeptMap，受数据权限约束）。</summary>
    private async Task<IReadOnlyDictionary<long, DeptDO>> DeptMapAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope,
        IReadOnlyList<AdminUserDO> users)
    {
        var ids = users.Where(user => user.DeptId is not null).Select(user => user.DeptId!.Value).Distinct().ToList();
        var rows = await deptService.GetDeptListAsync(db, tenant, dataScope, ids).ConfigureAwait(false);
        return rows.ToDictionary(row => row.Id);
    }

    /// <summary>请求的岗位编号按 Java HashSet 去重排序；null 时为 null（调用前已拒绝 null 成员）。</summary>
    private static List<long>? PostIdsOf(UserSaveReqVO request) =>
        request.PostIds is { } ids ? HashSetUtils.Order(ids.Select(id => id!.Value)) : null;

    /// <summary>模板里的变量全部为空串时 mzt 不记录（LogRecordInterceptor）；variables 是这些变量拼起来的文本。</summary>
    private static OperateLogRecord? Record(string subType, long bizId, string variables, string action) =>
        variables.Length == 0 ? null : new OperateLogRecord(LogType, subType, bizId, action);

    private Task DispatchAsync(TenantScope tenant, OperateLogRequest operation, OperateLogRecord? record) =>
        record is null || tenant.IsIgnore ? Task.CompletedTask : operateLogs.DispatchAsync(tenant.Id, operation, record);

    private static ISugarQueryable<AdminUserDO> Query(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope) =>
        db.TenantQueryable<AdminUserDO>(tenant).DataScope(dataScope, "dept_id", "id");

    private static IUpdateable<AdminUserDO> UpdateQuery(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope) =>
        db.TenantUpdateable<AdminUserDO>(tenant).DataScope(dataScope, "dept_id", "id");

    private static async Task<AdminUserDO?> SelectFirstAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope,
        Expression<Func<AdminUserDO, bool>> where)
    {
        var rows = await Query(db, tenant, dataScope).Where(where).OrderBy(it => it.Id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    private static string? Text(long? value) => value?.ToString(CultureInfo.InvariantCulture);

    private static string? Text(int? value) => value?.ToString(CultureInfo.InvariantCulture);
}
