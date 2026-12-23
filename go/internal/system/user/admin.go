package user

import (
	"context"
	"errors"
	"slices"
	"strconv"
	"strings"

	"golang.org/x/crypto/bcrypt"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/common/util/str"
	"yudao-server-family/go/internal/framework/datapermission"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/operatelog"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/api"
	"yudao-server-family/go/internal/system/dept"
	"yudao-server-family/go/internal/system/dict"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/permission"
	"yudao-server-family/go/internal/system/post"
)

// errNullUserID 批量删除用户的 ids 含 null 成员（Java 清理缓存时键为 null）。
var errNullUserID = errors.New("批量删除用户的编号含 null（缓存键为 null）")

// TokenRemover 管理员令牌的吊销（OAuth2TokenService#removeAdminUserTokens），由 oauth2/token 实现后注入。
type TokenRemover interface {
	RemoveAdminUserTokens(ctx context.Context, tx *gorm.DB, scope tenant.Scope, userIDs []int64, operator *int64) ([]string, error)
	UncacheAfterCommit(tokens []string)
}

// Deps 用户管理用到的其它服务。
type Deps struct {
	Depts       *dept.Service
	Posts       *post.Service
	Permissions *permission.Service
	Dicts       *dict.Service
	Logs        operatelog.Writer
	// Configs 读参数配置（注册开关 system.user.register-enabled）。
	Configs api.ConfigAPI
}

// validateIgnore AdminUserServiceImpl#validateUserForCreateOrUpdate 用 DataPermissionUtils.executeIgnore 包裹。
var validateIgnore = datapermission.Ignore("AdminUserServiceImpl#validateUserForCreateOrUpdate DataPermissionUtils.executeIgnore")

// errPasswordNull 创建时 id 不为空跳过了密码校验、密码为 null，Java BCrypt 编码 null 抛异常，按系统异常返回。
var errPasswordNull = errors.New("密码为 null")

// errNicknameNull system_users.nickname 为 NOT NULL，Java 插入 null 时写库失败，按系统异常返回。
var errNicknameNull = errors.New("system_users.nickname 不能为 null")

// errUserIDNull 修改用户时 id 为 null，Java 比较昵称、头像时抛异常，按系统异常返回。
var errUserIDNull = errors.New("修改用户的编号为 null")

// errProfileUserMissing 个人中心取不到登录用户时 Java NPE，按系统异常返回。
var errProfileUserMissing = errors.New("登录用户不存在")

// SetDeps 注入用户管理用到的服务。
func (s *Service) SetDeps(deps Deps, tokens TokenRemover) {
	s.deps = deps
	s.tokens = tokens
}

// scoped system_users 的查询：租户 + 部门数据权限。
func (s *Service) scoped(ctx context.Context, gdb *gorm.DB, ts tenant.Scope, ds datapermission.Scope) *gorm.DB {
	return ds.Users(s.repo.query(ctx, gdb, ts), model.TableUsers)
}

// lockScoped 在事务里对数据权限、租户范围内的用户行加排他锁，返回是否匹配到行（对应 Java updateById 的 matched rows；
// Go MySQL 驱动默认返回 changed rows，幂等的禁用不会计数）。锁序：用户行先于刷新令牌行、访问令牌行。
func (s *Service) lockScoped(ctx context.Context, tx *gorm.DB, ts tenant.Scope, ds datapermission.Scope, id int64) (bool, error) {
	found, err := first(s.scoped(ctx, tx, ts, ds).Where("id = ?", id).Clauses(clause.Locking{Strength: clause.LockingStrengthUpdate}))
	return found != nil, err
}

func (s *Service) selectByID(ctx context.Context, gdb *gorm.DB, ts tenant.Scope, ds datapermission.Scope, id int64) (*model.AdminUser, error) {
	return first(s.scoped(ctx, gdb, ts, ds).Where("id = ?", id).Order("id"))
}

// EncodePassword BCryptPasswordEncoder#encode（强度 10）。
func EncodePassword(raw string) (string, error) {
	hash, err := bcrypt.GenerateFromPassword([]byte(raw), 10)
	return string(hash), err
}

// userRow 插入 system_users 的行：可空的列用指针，nil 时不写（取列默认值）。
type userRow struct {
	ID       int64      `gorm:"column:id;primaryKey"`
	Username string     `gorm:"column:username"`
	Password string     `gorm:"column:password"`
	Nickname string     `gorm:"column:nickname"`
	Remark   *string    `gorm:"column:remark"`
	DeptID   *int64     `gorm:"column:dept_id"`
	PostIDs  db.LongSet `gorm:"column:post_ids"`
	Email    *string    `gorm:"column:email"`
	Mobile   *string    `gorm:"column:mobile"`
	Sex      *int32     `gorm:"column:sex"`
	Avatar   *string    `gorm:"column:avatar"`
	Status   int        `gorm:"column:status"`
	TenantID int64      `gorm:"column:tenant_id"`
	model.Audit
}

// CreateUser AdminUserServiceImpl#createUser：在调用方事务里校验租户账号额度（计数受数据权限约束）与唯一性，插入用户和
// 用户岗位，返回编号与「创建用户」操作日志（昵称为空时 mzt 不记录，返回 nil）。
func (s *Service) CreateUser(ctx context.Context, tx *gorm.DB, ts tenant.Scope, ds datapermission.Scope, operator *int64, req *UserSaveReqVO) (int64, *operatelog.Record, error) {
	if err := s.validateAccountCount(ctx, tx, ts, ds); err != nil {
		return 0, nil, err
	}
	if _, err := s.validateUserForCreateOrUpdate(ctx, tx, ts, nil, req); err != nil {
		return 0, nil, err
	}
	if req.Password == nil {
		return 0, nil, errPasswordNull
	}
	if req.Nickname == nil {
		return 0, nil, errNicknameNull
	}
	password, err := EncodePassword(*req.Password)
	if err != nil {
		return 0, nil, err
	}
	tenantID, err := ts.InsertID()
	if err != nil {
		return 0, nil, err
	}
	var postIDs db.LongSet
	if req.PostIDs != nil {
		postIDs = db.Normalize(req.PostIDs)
	}
	// AdminUserServiceImpl#createUser 用 BeanUtils.toBean 带上请求里的 id（db.AutoID）
	row := &userRow{
		ID:       db.AutoID(req.ID),
		Username: *req.Username, Password: password, Nickname: *req.Nickname, Remark: req.Remark, DeptID: req.DeptID,
		PostIDs: postIDs, Email: req.Email, Mobile: req.Mobile, Sex: req.Sex, Avatar: req.Avatar,
		Status: commonenums.StatusEnable, TenantID: tenantID,
	}
	if err := db.InsertRow(tx.WithContext(ctx), model.TableUsers, row, operator); err != nil {
		return 0, nil, err
	}
	if err := db.CheckGeneratedKey(row.ID); err != nil {
		return 0, nil, err
	}
	if len(postIDs) > 0 {
		if err := s.deps.Posts.InsertUserPosts(ctx, tx, ts, operator, row.ID, postIDs); err != nil {
			return 0, nil, err
		}
	}
	return row.ID, userRecord(enums.LogUserCreateSubType, row.ID, row.Nickname, "创建了用户【"+row.Nickname+"】"), nil
}

// userRecord 用户操作日志；模板里的变量全部为空串时 mzt 不记录（LogRecordInterceptor#saveLog）。
func userRecord(subType string, bizID int64, nickname, action string, extraParts ...string) *operatelog.Record {
	if nickname == "" && strings.Join(extraParts, "") == "" {
		return nil
	}
	return &operatelog.Record{Type: enums.LogUserType, SubType: subType, BizID: bizID, Action: action}
}

// validateAccountCount TenantServiceImpl#handleTenantInfo + userMapper.selectCount()：租户内（受数据权限约束的）用户数
// 达到账号额度时拒绝。
func (s *Service) validateAccountCount(ctx context.Context, tx *gorm.DB, ts tenant.Scope, ds datapermission.Scope) error {
	tenantID, ok := ts.ID()
	if !ok {
		return errors.New("创建用户需要租户上下文")
	}
	var tenants []model.Tenant
	if err := db.NotDeleted(tx.WithContext(ctx).Table(model.TableTenant), model.TableTenant).Where("id = ?", tenantID).
		Limit(1).Find(&tenants).Error; err != nil {
		return err
	}
	if len(tenants) == 0 {
		return errors.New("当前租户不存在")
	}
	var count int64
	if err := s.scoped(ctx, tx, ts, ds).Count(&count).Error; err != nil {
		return err
	}
	if count >= int64(tenants[0].AccountCount) {
		return exception.New(enums.UserCountMax, tenants[0].AccountCount)
	}
	return nil
}

// validateUserForCreateOrUpdate AdminUserServiceImpl#validateUserForCreateOrUpdate（忽略数据权限）。
func (s *Service) validateUserForCreateOrUpdate(ctx context.Context, tx *gorm.DB, ts tenant.Scope, id *int64, req *UserSaveReqVO) (*model.AdminUser, error) {
	var old *model.AdminUser
	if id != nil {
		found, err := s.selectByID(ctx, tx, ts, validateIgnore, *id)
		if err != nil {
			return nil, err
		}
		if found == nil {
			return nil, exception.New(enums.UserNotExists)
		}
		old = found
	}
	if err := s.validateUnique(ctx, tx, ts, validateIgnore, id, "username", req.Username, enums.UserUsernameExists); err != nil {
		return nil, err
	}
	if err := s.validateUnique(ctx, tx, ts, validateIgnore, id, "mobile", req.Mobile, enums.UserMobileExists); err != nil {
		return nil, err
	}
	if err := s.validateUnique(ctx, tx, ts, validateIgnore, id, "email", req.Email, enums.UserEmailExists); err != nil {
		return nil, err
	}
	if req.DeptID != nil {
		if err := s.deps.Depts.ValidateDeptList(ctx, tx, ts, validateIgnore, []int64{*req.DeptID}); err != nil {
			return nil, err
		}
	}
	if req.PostIDsHasNull {
		return nil, exception.New(enums.PostNotFound)
	}
	if err := s.deps.Posts.ValidatePostList(ctx, tx, ts, req.PostIDs); err != nil {
		return nil, err
	}
	return old, nil
}

// validateUnique validateUsernameUnique、validateMobileUnique、validateEmailUnique：空白值跳过（StrUtil.isBlank），
// 库里已有多行时按系统异常（selectOne）。
func (s *Service) validateUnique(ctx context.Context, tx *gorm.DB, ts tenant.Scope, ds datapermission.Scope, id *int64, column string, value *string, code exception.ErrorCode) error {
	if value == nil || str.IsBlank(*value) {
		return nil
	}
	found, err := db.SelectOne[model.AdminUser](s.scoped(ctx, tx, ts, ds).Where(column+" = ?", *value))
	if err != nil || found == nil {
		return err
	}
	if id == nil || found.ID != *id {
		return exception.New(code)
	}
	return nil
}

// CreateUserWithLog 管理后台创建用户：事务提交后写操作日志。
func (s *Service) CreateUserWithLog(ctx context.Context, op operatelog.Request, ts tenant.Scope, ds datapermission.Scope, req *UserSaveReqVO) (int64, error) {
	var id int64
	var record *operatelog.Record
	err := s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var err error
		id, record, err = s.CreateUser(ctx, tx, ts, ds, op.Operator(), req)
		return err
	})
	if err != nil {
		return 0, err
	}
	s.dispatch(ctx, ts, op, record)
	return id, nil
}

func (s *Service) dispatch(ctx context.Context, ts tenant.Scope, op operatelog.Request, record *operatelog.Record) {
	if tenantID, ok := ts.ID(); ok && record != nil {
		operatelog.Dispatch(ctx, s.deps.Logs, tenantID, op, *record)
	}
}

// UpdateUser AdminUserServiceImpl#updateUser：不改密码；只写非 null 的字段（更新受数据权限约束，范围外的用户不更新但照常
// 返回成功）；用户岗位按请求重建（postIds 为 null 时清空关联表，但不改 post_ids 列）；提交后写带字段差异的操作日志。
func (s *Service) UpdateUser(ctx context.Context, op operatelog.Request, ts tenant.Scope, ds datapermission.Scope, req *UserSaveReqVO) error {
	req.Password = nil
	var record *operatelog.Record
	err := s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		old, err := s.validateUserForCreateOrUpdate(ctx, tx, ts, req.ID, req)
		if err != nil {
			return err
		}
		if req.ID == nil {
			// MyBatis-Plus updateById 的 id 为 null 时不更新。插入用户岗位时省略为 null 的 user_id，落到列默认值 0；按
			// user_id 为 null 查不到已有的行，所以每次都插入。publishUserProfileUpdatedIfChanged 比较非 null 的昵称、头像时
			// 旧用户为 null 而 NPE，岗位一起回滚。取不到修改前的用户，mzt 不记录日志
			if len(req.PostIDs) > 0 {
				if err := s.deps.Posts.InsertUserPosts(ctx, tx, ts, op.Operator(), 0, db.HashSetOrder(req.PostIDs)); err != nil {
					return err
				}
			}
			if req.Nickname != nil || req.Avatar != nil {
				return errUserIDNull
			}
			return nil
		}
		values := map[string]any{}
		db.SetIfNotNil(values, "username", req.Username)
		db.SetIfNotNil(values, "nickname", req.Nickname)
		db.SetIfNotNil(values, "remark", req.Remark)
		db.SetIfNotNil(values, "dept_id", req.DeptID)
		if req.PostIDs != nil {
			values["post_ids"] = db.Normalize(req.PostIDs)
		}
		db.SetIfNotNil(values, "email", req.Email)
		db.SetIfNotNil(values, "mobile", req.Mobile)
		db.SetIfNotNil(values, "sex", req.Sex)
		db.SetIfNotNil(values, "avatar", req.Avatar)
		if _, err := db.Updates(s.scoped(ctx, tx, ts, ds).Where("id = ?", *req.ID), values, op.Operator()); err != nil {
			return err
		}
		if err := s.updateUserPost(ctx, tx, ts, op.Operator(), *req.ID, req.PostIDs); err != nil {
			return err
		}
		diff, err := s.userDiff(ctx, tx, ts, ds, old, req)
		if err != nil {
			return err
		}
		record = userRecord(enums.LogUserUpdateSubType, *req.ID, old.Nickname, "更新了用户【"+old.Nickname+"】: "+diff, diff)
		return nil
	})
	if err != nil {
		return err
	}
	s.dispatch(ctx, ts, op, record)
	return nil
}

// updateUserPost AdminUserServiceImpl#updateUserPost。
func (s *Service) updateUserPost(ctx context.Context, tx *gorm.DB, ts tenant.Scope, operator *int64, userID int64, postIDs []int64) error {
	current, err := s.deps.Posts.UserPostIDs(ctx, tx, ts, userID)
	if err != nil {
		return err
	}
	wanted := db.HashSetOrder(postIDs)
	current = db.HashSetOrder(current)
	var created, removed []int64
	for _, id := range wanted {
		if !slices.Contains(current, id) {
			created = append(created, id)
		}
	}
	for _, id := range current {
		if !slices.Contains(wanted, id) {
			removed = append(removed, id)
		}
	}
	if len(created) > 0 {
		if err := s.deps.Posts.InsertUserPosts(ctx, tx, ts, operator, userID, created); err != nil {
			return err
		}
	}
	if len(removed) > 0 {
		return s.deps.Posts.DeleteUserPosts(ctx, tx, ts, userID, removed)
	}
	return nil
}

// userDiff UserSaveReqVO 上 @DiffLogField 字段的差异：部门显示部门名（受数据权限约束，查不到为空串），岗位显示岗位名，
// 性别显示字典标签。
func (s *Service) userDiff(ctx context.Context, tx *gorm.DB, ts tenant.Scope, ds datapermission.Scope, old *model.AdminUser, req *UserSaveReqVO) (string, error) {
	deptName := func(id *int64) (string, error) {
		if id == nil {
			return "", nil
		}
		found, err := s.deps.Depts.GetDeptMap(ctx, tx, ts, ds, []int64{*id})
		if err != nil {
			return "", err
		}
		return found[*id].Name, nil
	}
	postName := func(id int64) (string, error) {
		found, err := s.deps.Posts.GetPost(ctx, tx, ts, id)
		if err != nil || found == nil {
			return "", err
		}
		return found.Name, nil
	}
	sexLabel := func(value *string) (string, error) {
		if value == nil || *value == "" {
			return "", nil
		}
		label, _, err := s.deps.Dicts.ParseDictDataLabel(ctx, tx, enums.DictTypeUserSex, *value)
		return label, err
	}
	oldDept, err := deptName(old.DeptID)
	if err != nil {
		return "", err
	}
	newDept, err := deptName(req.DeptID)
	if err != nil {
		return "", err
	}
	oldSexText, newSexText := intPtrText(old.Sex), int32PtrText(req.Sex)
	oldSex, err := sexLabel(oldSexText)
	if err != nil {
		return "", err
	}
	newSex, err := sexLabel(newSexText)
	if err != nil {
		return "", err
	}
	var added, removed []string
	oldPosts, newPosts := db.HashSetOrder(old.PostIDs), db.HashSetOrder(req.PostIDs)
	for _, id := range newPosts {
		if !slices.Contains(oldPosts, id) {
			name, err := postName(id)
			if err != nil {
				return "", err
			}
			added = append(added, name)
		}
	}
	for _, id := range oldPosts {
		if !slices.Contains(newPosts, id) {
			name, err := postName(id)
			if err != nil {
				return "", err
			}
			removed = append(removed, name)
		}
	}
	diff := (&operatelog.Diff{}).
		Scalar("username", "用户账号", &old.Username, req.Username).
		Scalar("nickname", "用户昵称", &old.Nickname, req.Nickname).
		Scalar("remark", "备注", old.Remark, req.Remark).
		ScalarShown("deptId", "部门", int64PtrText(old.DeptID), int64PtrText(req.DeptID), oldDept, newDept).
		Set("postIds", "岗位", added, removed).
		Scalar("email", "用户邮箱", old.Email, req.Email).
		Scalar("mobile", "手机号码", old.Mobile, req.Mobile).
		ScalarShown("sex", "用户性别", oldSexText, newSexText, oldSex, newSex).
		Scalar("avatar", "用户头像", old.Avatar, req.Avatar)
	return diff.String(), nil
}

// UpdateUserPassword AdminUserServiceImpl#updateUserPassword(id, password)：提交后写「重置用户密码」操作日志。
func (s *Service) UpdateUserPassword(ctx context.Context, op operatelog.Request, ts tenant.Scope, ds datapermission.Scope, id int64, password string) error {
	record, err := s.UpdateUserPasswordTx(ctx, s.db, op, ts, ds, id, password)
	if err != nil {
		return err
	}
	s.DispatchLog(ctx, ts, op, record)
	return nil
}

// UpdateUserPasswordTx 在调用方事务 tx 里执行 UpdateUserPassword 的校验与更新，返回提交后要写的操作日志。
func (s *Service) UpdateUserPasswordTx(ctx context.Context, tx *gorm.DB, op operatelog.Request, ts tenant.Scope, ds datapermission.Scope, id int64, password string) (*operatelog.Record, error) {
	found, err := s.validateUserExists(ctx, tx, ts, ds, id)
	if err != nil {
		return nil, err
	}
	encoded, err := EncodePassword(password)
	if err != nil {
		return nil, err
	}
	if _, err := db.Updates(s.scoped(ctx, tx, ts, ds).Where("id = ?", id), map[string]any{"password": encoded}, op.Operator()); err != nil {
		return nil, err
	}
	return userRecord(enums.LogUserUpdatePasswordType, id, found.Nickname, "重置了用户【"+found.Nickname+"】的密码"), nil
}

// DispatchLog 事务提交后写操作日志。
func (s *Service) DispatchLog(ctx context.Context, ts tenant.Scope, op operatelog.Request, record *operatelog.Record) {
	s.dispatch(ctx, ts, op, record)
}

func (s *Service) validateUserExists(ctx context.Context, tx *gorm.DB, ts tenant.Scope, ds datapermission.Scope, id int64) (*model.AdminUser, error) {
	found, err := s.selectByID(ctx, tx, ts, ds, id)
	if err != nil {
		return nil, err
	}
	if found == nil {
		return nil, exception.New(enums.UserNotExists)
	}
	return found, nil
}

// validateUserNotAdmin AdminUserServiceImpl#validateUserNotAdmin：用户有超级管理员或租户管理员角色（不看角色状态）时拒绝。
func (s *Service) validateUserNotAdmin(ctx context.Context, tx *gorm.DB, ts tenant.Scope, id int64, code exception.ErrorCode) error {
	roleIDs, err := s.deps.Permissions.UserRoleIDs(ctx, tx, ts, id)
	if err != nil || len(roleIDs) == 0 {
		return err
	}
	roles, err := s.deps.Permissions.RolesByIDs(ctx, tx, ts, roleIDs)
	if err != nil {
		return err
	}
	for _, role := range roles {
		if role.Code == enums.RoleCodeSuperAdmin || role.Code == enums.RoleCodeTenantAdmin {
			return exception.New(code)
		}
	}
	return nil
}

// UpdateUserStatus AdminUserServiceImpl#updateUserStatus（READ_COMMITTED）：禁用时校验不是管理员；用户行匹配且为禁用时
// 在同一事务里吊销该用户的令牌（状态本来就是禁用的幂等请求也吊销），提交后清缓存。
func (s *Service) UpdateUserStatus(ctx context.Context, operator *int64, ts tenant.Scope, ds datapermission.Scope, id int64, status int32) error {
	var tokens []string
	err := s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if _, err := s.validateUserExists(ctx, tx, ts, ds, id); err != nil {
			return err
		}
		disable := status == commonenums.StatusDisable
		if disable {
			if err := s.validateUserNotAdmin(ctx, tx, ts, id, enums.UserAdminNotAllowDisable); err != nil {
				return err
			}
		}
		matched, err := s.lockScoped(ctx, tx, ts, ds, id)
		if err != nil {
			return err
		}
		if _, err := db.Updates(s.scoped(ctx, tx, ts, ds).Where("id = ?", id), map[string]any{"status": status}, operator); err != nil {
			return err
		}
		if matched && disable {
			tokens, err = s.tokens.RemoveAdminUserTokens(ctx, tx, ts, []int64{id}, operator)
		}
		return err
	}, db.ReadCommitted)
	if err != nil {
		return err
	}
	s.tokens.UncacheAfterCommit(tokens)
	return nil
}

// DeleteUser AdminUserServiceImpl#deleteUser（READ_COMMITTED）：删除成功时同一事务里吊销令牌；删除用户角色与用户岗位；提交后清缓存并写
// 「删除用户」操作日志。
func (s *Service) DeleteUser(ctx context.Context, op operatelog.Request, ts tenant.Scope, ds datapermission.Scope, id int64) error {
	var tokens []string
	var record *operatelog.Record
	err := s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		found, err := s.validateUserExists(ctx, tx, ts, ds, id)
		if err != nil {
			return err
		}
		if err := s.validateUserNotAdmin(ctx, tx, ts, id, enums.UserAdminNotAllowDelete); err != nil {
			return err
		}
		deleted, err := db.MarkDeletedBy(s.scoped(ctx, tx, ts, ds).Where("id = ?", id), model.TableUsers, op.Operator())
		if err != nil {
			return err
		}
		if deleted > 0 {
			if tokens, err = s.tokens.RemoveAdminUserTokens(ctx, tx, ts, []int64{id}, op.Operator()); err != nil {
				return err
			}
		}
		if err := s.deps.Permissions.ProcessUserDeleted(ctx, tx, ts, id); err != nil {
			return err
		}
		if err := s.deps.Posts.DeleteUserPosts(ctx, tx, ts, id, nil); err != nil {
			return err
		}
		record = userRecord(enums.LogUserDeleteSubType, id, found.Nickname, "删除了用户【"+found.Nickname+"】")
		return nil
	}, db.ReadCommitted)
	if err != nil {
		return err
	}
	s.tokens.UncacheAfterCommit(tokens)
	s.dispatch(ctx, ts, op, record)
	return nil
}

// DeleteUserList AdminUserServiceImpl#deleteUserList（READ_COMMITTED）：先逐个校验不是管理员；按编号升序去重删除；只吊销实际删除的用户的
// 令牌；没有操作日志。
//
// ids 含 null 成员时，Java 校验（null 没有角色，通过）、删除之后，在 processUserDeleted(null) 的
// @CacheEvict(key = "#userId") 上因缓存键为 null 抛 IllegalArgumentException，整体回滚、按系统异常返回。
func (s *Service) DeleteUserList(ctx context.Context, operator *int64, ts tenant.Scope, ds datapermission.Scope, list web.LongList) error {
	ids := list.Values
	var tokens []string
	err := s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		for _, id := range ids {
			if err := s.validateUserNotAdmin(ctx, tx, ts, id, enums.UserAdminNotAllowDelete); err != nil {
				return err
			}
		}
		if list.HasNull() {
			return errNullUserID
		}
		sorted := slices.Clone(ids)
		slices.Sort(sorted)
		sorted = slices.Compact(sorted)
		var deletedIDs []int64
		for _, id := range sorted {
			deleted, err := db.MarkDeletedBy(s.scoped(ctx, tx, ts, ds).Where("id = ?", id), model.TableUsers, operator)
			if err != nil {
				return err
			}
			if deleted > 0 {
				deletedIDs = append(deletedIDs, id)
			}
		}
		var err error
		if tokens, err = s.tokens.RemoveAdminUserTokens(ctx, tx, ts, deletedIDs, operator); err != nil {
			return err
		}
		for _, id := range ids {
			if err := s.deps.Permissions.ProcessUserDeleted(ctx, tx, ts, id); err != nil {
				return err
			}
			if err := s.deps.Posts.DeleteUserPosts(ctx, tx, ts, id, nil); err != nil {
				return err
			}
		}
		return nil
	}, db.ReadCommitted)
	if err != nil {
		return err
	}
	s.tokens.UncacheAfterCommit(tokens)
	return nil
}

// GetUserPage AdminUserServiceImpl#getUserPage：按角色筛选时先取角色的用户（没有时直接返回空页）；按部门筛选时包含子部门
// （子部门查询受数据权限约束）。
func (s *Service) GetUserPage(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, req *UserPageReqVO) (int64, []model.AdminUser, error) {
	var userIDs []int64
	if req.RoleID != nil {
		ids, err := s.deps.Permissions.UserIDsByRoleID(ctx, ts, *req.RoleID)
		if err != nil || len(ids) == 0 {
			return 0, nil, err
		}
		userIDs = ids
	}
	var deptIDs []int64
	if req.DeptID != nil {
		children, err := s.deps.Depts.GetChildDeptList(ctx, ts, ds, []int64{*req.DeptID})
		if err != nil {
			return 0, nil, err
		}
		for _, child := range children {
			deptIDs = append(deptIDs, child.ID)
		}
		deptIDs = append(deptIDs, *req.DeptID)
	}
	var rows []model.AdminUser
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(s.scoped(ctx, s.db, ts, ds), "username", req.Username)
		q = db.LikeIfPresent(q, "mobile", req.Mobile)
		q = db.EqIfPresent(q, "status", req.Status)
		q = db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
		q = db.InIfPresent(q, "dept_id", deptIDs)
		return db.InIfPresent(q, "id", userIDs)
	}, "id DESC", req.Page, &rows)
	return total, rows, err
}

// GetUserList AdminUserServiceImpl#getUserList(ids)。
func (s *Service) GetUserList(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, ids []int64) ([]model.AdminUser, error) {
	if len(ids) == 0 {
		return nil, nil
	}
	var rows []model.AdminUser
	err := s.scoped(ctx, s.db, ts, ds).Where("id IN ?", ids).Order("id").Find(&rows).Error
	return rows, err
}

// GetUserListByStatus AdminUserMapper#selectListByStatusAndDeptId。
func (s *Service) GetUserListByStatus(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, status int, deptID *int64) ([]model.AdminUser, error) {
	var rows []model.AdminUser
	q := db.EqIfPresent(s.scoped(ctx, s.db, ts, ds).Where("status = ?", status), "dept_id", deptID)
	err := q.Order("id").Find(&rows).Error
	return rows, err
}

// GetUserListByNickname AdminUserMapper#selectListByNickname。
func (s *Service) GetUserListByNickname(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, nickname string) ([]model.AdminUser, error) {
	var rows []model.AdminUser
	err := s.scoped(ctx, s.db, ts, ds).Where("nickname LIKE ?", "%"+nickname+"%").Order("id").Find(&rows).Error
	return rows, err
}

// GetUserScoped AdminUserServiceImpl#getUser（受数据权限约束）。
func (s *Service) GetUserScoped(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, id int64) (*model.AdminUser, error) {
	return s.selectByID(ctx, s.db, ts, ds, id)
}

// DeptMap 用户的部门（DeptService#getDeptMap，受数据权限约束）。
func (s *Service) DeptMap(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, users []model.AdminUser) (map[int64]model.Dept, error) {
	var ids []int64
	for _, row := range users {
		if row.DeptID != nil {
			ids = append(ids, *row.DeptID)
		}
	}
	return s.deps.Depts.GetDeptMap(ctx, nil, ts, ds, ids)
}

// ---------- 个人中心 ----------

// GetUserProfile UserProfileController#getUserProfile（@DataPermission(enable = false)）。
func (s *Service) GetUserProfile(ctx context.Context, ts tenant.Scope, userID int64) (*UserProfileRespVO, error) {
	ignore := datapermission.Ignore("UserProfileController#getUserProfile @DataPermission(enable = false)")
	found, err := s.selectByID(ctx, s.db, ts, ignore, userID)
	if err != nil {
		return nil, err
	}
	if found == nil {
		return nil, errProfileUserMissing
	}
	roleIDs, err := s.deps.Permissions.UserRoleIDs(ctx, nil, ts, userID)
	if err != nil {
		return nil, err
	}
	roles, err := s.deps.Permissions.RolesByIDs(ctx, nil, ts, roleIDs)
	if err != nil {
		return nil, err
	}
	resp := &UserProfileRespVO{
		ID: web.Long(found.ID), Username: found.Username, Nickname: found.Nickname, Email: found.Email,
		Mobile: found.Mobile, Sex: found.Sex, Avatar: found.Avatar, LoginIP: found.LoginIP,
		LoginDate: web.TimePtr(found.LoginDate), CreateTime: web.Time(found.CreateTime),
		Roles: make([]permission.RoleSimpleRespVO, 0, len(roles)),
	}
	for _, role := range roles {
		resp.Roles = append(resp.Roles, permission.RoleSimpleRespVO{ID: web.Long(role.ID), Name: role.Name})
	}
	if found.DeptID != nil {
		depts, err := s.deps.Depts.GetDeptMap(ctx, nil, ts, ignore, []int64{*found.DeptID})
		if err != nil {
			return nil, err
		}
		if item, ok := depts[*found.DeptID]; ok {
			simple := dept.SimpleOf(item)
			resp.Dept = &simple
		}
	}
	if len(found.PostIDs) > 0 {
		posts, err := s.deps.Posts.GetPostList(ctx, nil, ts, found.PostIDs)
		if err != nil {
			return nil, err
		}
		resp.Posts = web.MapList(posts, post.SimpleOf)
	}
	return resp, nil
}

// UpdateUserProfile AdminUserServiceImpl#updateUserProfile（受数据权限约束）。
func (s *Service) UpdateUserProfile(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, userID int64, req *UserProfileUpdateReqVO) error {
	if _, err := s.validateUserExists(ctx, s.db, ts, ds, userID); err != nil {
		return err
	}
	id := userID
	if err := s.validateUnique(ctx, s.db, ts, ds, &id, "email", req.Email, enums.UserEmailExists); err != nil {
		return err
	}
	if err := s.validateUnique(ctx, s.db, ts, ds, &id, "mobile", req.Mobile, enums.UserMobileExists); err != nil {
		return err
	}
	values := map[string]any{}
	db.SetIfNotNil(values, "nickname", req.Nickname)
	db.SetIfNotNil(values, "email", req.Email)
	db.SetIfNotNil(values, "mobile", req.Mobile)
	db.SetIfNotNil(values, "sex", req.Sex)
	db.SetIfNotNil(values, "avatar", req.Avatar)
	_, err := db.Updates(s.scoped(ctx, s.db, ts, ds).Where("id = ?", userID), values, &id)
	return err
}

// UpdateUserProfilePassword AdminUserServiceImpl#updateUserPassword(id, reqVO)：校验旧密码后更新（受数据权限约束）。
func (s *Service) UpdateUserProfilePassword(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, userID int64, req *UserProfileUpdatePasswordReqVO) error {
	found, err := s.validateUserExists(ctx, s.db, ts, ds, userID)
	if err != nil {
		return err
	}
	if !s.IsPasswordMatch(*req.OldPassword, found.Password) {
		return exception.New(enums.UserPasswordFailed)
	}
	encoded, err := EncodePassword(*req.NewPassword)
	if err != nil {
		return err
	}
	id := userID
	_, err = db.Updates(s.scoped(ctx, s.db, ts, ds).Where("id = ?", userID), map[string]any{"password": encoded}, &id)
	return err
}

func intPtrText(value *int) *string {
	if value == nil {
		return nil
	}
	text := strconv.Itoa(*value)
	return &text
}

func int32PtrText(value *int32) *string {
	if value == nil {
		return nil
	}
	text := strconv.Itoa(int(*value))
	return &text
}

func int64PtrText(value *int64) *string {
	if value == nil {
		return nil
	}
	text := strconv.FormatInt(*value, 10)
	return &text
}
