package user

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"slices"
	"strconv"
	"strings"
	"unicode"

	"github.com/gin-gonic/gin"
	"gorm.io/gorm"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/datapermission"
	"yudao-server-family/go/internal/framework/db"
	fwdict "yudao-server-family/go/internal/framework/dict"
	"yudao-server-family/go/internal/framework/excel"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/dict"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// importHeaders UserImportExcelVO 的 @ExcelProperty，按字段声明顺序；导入模板用同一表头。
var importHeaders = []string{"登录名称", "用户名称", "部门编号", "用户邮箱", "手机号码", "用户性别", "账号状态"}

// initPasswordKey AdminUserServiceImpl.USER_INIT_PASSWORD_KEY。
const initPasswordKey = "system.user.init-password"

// UserImportExcelVO 用户导入的一行（Java UserImportExcelVO）。
type UserImportExcelVO struct {
	Username *string
	Nickname *string
	DeptID   *int64
	Email    *string
	Mobile   *string
	Sex      *int
	Status   *int
}

// UserImportRespVO 管理后台 - 用户导入 Response VO。
type UserImportRespVO struct {
	CreateUsernames  []string   `json:"createUsernames"`
	UpdateUsernames  []string   `json:"updateUsernames"`
	FailureUsernames FailureMap `json:"failureUsernames"`
}

// FailureMap 导入失败的用户名与原因（LinkedHashMap）：按首次出现的顺序输出，同名再次失败时覆盖原因、位置不变。
type FailureMap struct {
	keys    []string
	reasons map[string]string
}

// putIf reason 非空时记录失败原因。
func (m *FailureMap) putIf(username, reason string) {
	if reason != "" {
		m.put(username, reason)
	}
}

func (m *FailureMap) put(username, reason string) {
	if m.reasons == nil {
		m.reasons = map[string]string{}
	}
	if _, ok := m.reasons[username]; !ok {
		m.keys = append(m.keys, username)
	}
	m.reasons[username] = reason
}

// MarshalJSON 按插入顺序写出 JSON 对象。
func (m FailureMap) MarshalJSON() ([]byte, error) {
	var buf bytes.Buffer
	buf.WriteByte('{')
	for i, key := range m.keys {
		if i > 0 {
			buf.WriteByte(',')
		}
		for j, text := range []string{key, m.reasons[key]} {
			if j > 0 {
				buf.WriteByte(':')
			}
			encoded, err := web.Marshal(text)
			if err != nil {
				return nil, err
			}
			buf.Write(bytes.TrimSuffix(encoded, []byte("\n")))
		}
	}
	buf.WriteByte('}')
	return buf.Bytes(), nil
}

var _ json.Marshaler = FailureMap{}

// importUserRow 导入插入 system_users 的行（BeanUtils.toBean(importUser, AdminUserDO.class)）：为 nil 的字段不写，
// 取列默认值；昵称为 null 时违反 NOT NULL，与 Java 一样写库失败。
type importUserRow struct {
	ID       int64      `gorm:"column:id;primaryKey"`
	Username string     `gorm:"column:username"`
	Password string     `gorm:"column:password"`
	Nickname *string    `gorm:"column:nickname"`
	DeptID   *int64     `gorm:"column:dept_id"`
	PostIDs  db.LongSet `gorm:"column:post_ids"`
	Email    *string    `gorm:"column:email"`
	Mobile   *string    `gorm:"column:mobile"`
	Sex      *int       `gorm:"column:sex"`
	Status   *int       `gorm:"column:status"`
	TenantID int64      `gorm:"column:tenant_id"`
	model.Audit
}

// export UserController#exportUserList：用户数据.xls，工作表「数据」。
func (h *Handler) export(c *gin.Context) {
	req, err := bindPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ctx := c.Request.Context()
	req.Page.PageSize = web.PageSizeNone
	_, rows, err := h.service.GetUserPage(ctx, ts, ds, req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	depts, err := h.service.DeptMap(ctx, ts, ds, rows)
	if err != nil {
		web.Fail(c, err)
		return
	}
	dicts := fwdict.NewDicts(ctx, dict.NewExcelDicts(h.service.deps.Dicts))
	sheet := excel.NewSheet("数据", "用户编号", "用户名称", "用户昵称", "部门名称", "用户邮箱", "手机号码", "用户性别",
		"帐号状态", "最后登录IP", "最后登录时间")
	for _, row := range rows {
		resp := RespOf(row, depts)
		sex, err := excel.DictCell(dicts, dict.TypeUserSex, resp.Sex)
		if err != nil {
			web.Fail(c, err)
			return
		}
		status, err := excel.DictCell(dicts, dict.TypeCommonStatus, resp.Status)
		if err != nil {
			web.Fail(c, err)
			return
		}
		sheet.Add(excel.Long(resp.ID), excel.Text(resp.Username), excel.Text(resp.Nickname), excel.TextOf(resp.DeptName),
			excel.TextOf(resp.Email), excel.TextOf(resp.Mobile), sex, status, excel.TextOf(resp.LoginIP),
			excel.DateTimeOf(resp.LoginDate))
	}
	excel.Write(c, "用户数据.xls", sheet)
}

// importTemplate UserController#importTemplate：用户导入模板.xls，工作表「用户列表」，两行示例（性别、状态写字典标签）。
// Java 没有权限注解，只需登录。
func (h *Handler) importTemplate(c *gin.Context) {
	if err := web.Authorize(c); err != nil {
		web.Fail(c, err)
		return
	}
	dicts := fwdict.NewDicts(c.Request.Context(), dict.NewExcelDicts(h.service.deps.Dicts))
	sheet := excel.NewSheet("用户列表", importHeaders...)
	for _, sample := range []struct {
		username, nickname string
		deptID             int64
		email, mobile      string
		sex, status        int
	}{
		{"yunai", "芋道", 1, "yunai@iocoder.cn", "15601691300", enums.SexMale, commonenums.StatusEnable},
		{"yuanma", "源码", 2, "yuanma@iocoder.cn", "15601701300", enums.SexFemale, commonenums.StatusDisable},
	} {
		sex, err := excel.DictCell(dicts, dict.TypeUserSex, sample.sex)
		if err != nil {
			web.Fail(c, err)
			return
		}
		status, err := excel.DictCell(dicts, dict.TypeCommonStatus, sample.status)
		if err != nil {
			web.Fail(c, err)
			return
		}
		sheet.Add(excel.Text(sample.username), excel.Text(sample.nickname), excel.Long(sample.deptID),
			excel.Text(sample.email), excel.Text(sample.mobile), sex, status)
	}
	excel.Write(c, "用户导入模板.xls", sheet)
}

// importExcel UserController#importExcel：`@RequestParam("file") MultipartFile file`、`updateSupport`（查询串或
// multipart 文本字段，缺省 false，传成文件时报类型错误）先绑定，再判定权限，然后读取 Excel、导入。缺少文件部件或不是 multipart 请求时，
// GlobalExceptionHandler 没有对应的处理器，按系统异常（实跑：output/opus56-go/java-import）。
func (h *Handler) importExcel(c *gin.Context) {
	file := web.FormFile(c, "file")
	if file == nil {
		web.Fail(c, errors.New("用户导入缺少 file 文件部件"))
		return
	}
	updateSupport, err := web.OptionalFormBool(c, "updateSupport")
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	content, err := readUpload(file)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ctx := c.Request.Context()
	rows, err := readImportRows(fwdict.NewDicts(ctx, dict.NewExcelDicts(h.service.deps.Dicts)), content)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.ImportUserList(ctx, web.Operator(c), ts, ds, rows, updateSupport != nil && *updateSupport)
	web.Respond(c, resp, err)
}

func readUpload(file *web.UploadedFile) ([]byte, error) {
	reader, err := file.Open()
	if err != nil {
		return nil, err
	}
	defer reader.Close()
	return io.ReadAll(reader)
}

// readImportRows ExcelUtils.read(file, UserImportExcelVO.class)：性别、状态按字典标签转值（只认文本单元格），部门编号
// 不能转换为 Long 时整体报错。
func readImportRows(dicts *fwdict.Dicts, content []byte) ([]UserImportExcelVO, error) {
	rows, err := excel.Read(content)
	if err != nil {
		return nil, err
	}
	result := make([]UserImportExcelVO, 0, len(rows))
	for _, row := range rows {
		deptID, err := row.Long(importHeaders[2])
		if err != nil {
			return nil, err
		}
		sex, err := excel.DictInt(dicts, dict.TypeUserSex, row.Text(importHeaders[5]))
		if err != nil {
			return nil, err
		}
		status, err := excel.DictInt(dicts, dict.TypeCommonStatus, row.Text(importHeaders[6]))
		if err != nil {
			return nil, err
		}
		result = append(result, UserImportExcelVO{
			Username: row.String(importHeaders[0]), Nickname: row.String(importHeaders[1]), DeptID: deptID,
			Email: row.String(importHeaders[3]), Mobile: row.String(importHeaders[4]), Sex: sex, Status: status,
		})
	}
	return result, nil
}

// ImportUserList AdminUserServiceImpl#importUserList（READ_COMMITTED 事务）：逐行按 UserSaveReqVO 校验（密码取初始密码），
// 再校验手机、邮箱唯一与部门可用，不存在时插入、存在时按 updateSupport 更新非空字段；失败原因按用户名记录（校验失败
// 且用户名为空时按「第 N 行」）。禁用的用户在事务内吊销令牌，提交后清缓存。没有操作日志，不检查租户账号额度（Java 现状）。
// 数据权限范围外已有同名账号时按「用户账号已经存在」记为失败，不再插入重复账号（见 go/AGENTS.md）。
func (s *Service) ImportUserList(ctx context.Context, operator *int64, ts tenant.Scope, ds datapermission.Scope,
	rows []UserImportExcelVO, updateSupport bool) (*UserImportRespVO, error) {
	if len(rows) == 0 {
		return nil, exception.New(enums.UserImportListIsEmpty)
	}
	// 初始密码在事务之前读取：参数配置经 infra 的接口另取连接，放在事务里时连接池为 1 会互相等待（Java 在事务里读，
	// READ_COMMITTED 下读到的同样是当时已提交的值）
	initPassword, err := s.deps.Configs.GetConfigValueByKey(ctx, initPasswordKey)
	if err != nil {
		return nil, err
	}
	if initPassword == nil || *initPassword == "" {
		return nil, exception.New(enums.UserImportInitPassword)
	}
	resp := &UserImportRespVO{CreateUsernames: []string{}, UpdateUsernames: []string{}}
	var tokens []string
	err = s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var err error
		var disabled []int64
		for i, row := range rows {
			if err := s.importUser(ctx, tx, operator, ts, ds, row, i+1, *initPassword, updateSupport, resp, &disabled); err != nil {
				return err
			}
		}
		if len(disabled) > 0 {
			tokens, err = s.tokens.RemoveAdminUserTokens(ctx, tx, ts, disabled, operator)
		}
		return err
	}, db.ReadCommitted)
	if err != nil {
		return nil, err
	}
	s.tokens.UncacheAfterCommit(tokens)
	return resp, nil
}

// importUser 导入一行；业务校验失败记入 resp；写库等其它错误原样返回（整个事务回滚）。
func (s *Service) importUser(ctx context.Context, tx *gorm.DB, operator *int64, ts tenant.Scope, ds datapermission.Scope,
	row UserImportExcelVO, index int, initPassword string, updateSupport bool, resp *UserImportRespVO, disabled *[]int64) error {
	// 2.1.1 校验字段是否符合要求
	req := &UserSaveReqVO{Username: row.Username, Nickname: row.Nickname, DeptID: row.DeptID, Email: row.Email,
		Mobile: row.Mobile, Password: &initPassword}
	if row.Sex != nil {
		sex := int32(*row.Sex)
		req.Sex = &sex
	}
	if message := web.Violations(req); message != "" {
		key := "第 " + strconv.Itoa(index) + " 行"
		if row.Username != nil && !hutoolBlank(*row.Username) {
			key = *row.Username
		}
		resp.FailureUsernames.put(key, message)
		return nil
	}
	username := *row.Username // 校验通过时非空
	// 2.1.2 手机、邮箱唯一与部门可用（Java 传入的 username、postIds 为 null）
	_, err := s.validateUserForCreateOrUpdate(ctx, tx, ts, nil, &UserSaveReqVO{Mobile: row.Mobile, Email: row.Email, DeptID: row.DeptID})
	if failed, err := serviceMessage(err); err != nil || failed != "" {
		resp.FailureUsernames.putIf(username, failed)
		return err
	}
	// 2.2.1 不存在时插入（selectByUsername 受数据权限约束，已有多行时按系统异常）
	existing, err := db.SelectOne[model.AdminUser](s.scoped(ctx, tx, ts, ds).Where("username = ?", username))
	if err != nil {
		return err
	}
	if existing == nil {
		other, err := first(s.scoped(ctx, tx, ts, validateIgnore).Where("username = ?", username).Order("id"))
		if err != nil {
			return err
		}
		if other != nil {
			resp.FailureUsernames.put(username, enums.UserUsernameExists.Msg)
			return nil
		}
		return s.insertImportUser(ctx, tx, operator, ts, row, username, initPassword, resp)
	}
	// 2.2.2 已存在且不支持更新
	if !updateSupport {
		resp.FailureUsernames.put(username, enums.UserUsernameExists.Msg)
		return nil
	}
	// 2.2.3 管理员不能禁用
	disable := row.Status != nil && *row.Status == commonenums.StatusDisable
	if disable {
		failed, err := serviceMessage(s.validateUserNotAdmin(ctx, tx, ts, existing.ID, enums.UserAdminNotAllowDisable))
		if err != nil || failed != "" {
			resp.FailureUsernames.putIf(username, failed)
			return err
		}
	}
	// 2.2.4 更新非空字段；updateById 的返回值是匹配的行数（Go MySQL 驱动返回变化的行数，按加锁查询判断是否匹配）
	matched, err := s.lockScoped(ctx, tx, ts, ds, existing.ID)
	if err != nil {
		return err
	}
	values := map[string]any{}
	db.SetIfNotNil(values, "username", row.Username)
	db.SetIfNotNil(values, "nickname", row.Nickname)
	db.SetIfNotNil(values, "dept_id", row.DeptID)
	db.SetIfNotNil(values, "email", row.Email)
	db.SetIfNotNil(values, "mobile", row.Mobile)
	db.SetIfNotNil(values, "sex", row.Sex)
	db.SetIfNotNil(values, "status", row.Status)
	if _, err := db.Updates(s.scoped(ctx, tx, ts, ds).Where("id = ?", existing.ID), values, operator); err != nil {
		return err
	}
	if matched && disable && !slices.Contains(*disabled, existing.ID) {
		*disabled = append(*disabled, existing.ID)
	}
	resp.UpdateUsernames = append(resp.UpdateUsernames, username)
	return nil
}

func (s *Service) insertImportUser(ctx context.Context, tx *gorm.DB, operator *int64, ts tenant.Scope,
	row UserImportExcelVO, username, initPassword string, resp *UserImportRespVO) error {
	password, err := EncodePassword(initPassword)
	if err != nil {
		return err
	}
	tenantID, err := ts.InsertID()
	if err != nil {
		return err
	}
	insert := &importUserRow{
		Username: username, Password: password, Nickname: row.Nickname, DeptID: row.DeptID, PostIDs: db.LongSet{},
		Email: row.Email, Mobile: row.Mobile, Sex: row.Sex, Status: row.Status, TenantID: tenantID,
	}
	if err := db.InsertRow(tx.WithContext(ctx), model.TableUsers, insert, operator); err != nil {
		return err
	}
	resp.CreateUsernames = append(resp.CreateUsernames, username)
	return nil
}

// serviceMessage 只把业务异常（Java ServiceException）转为失败原因，其它错误照常返回。
func serviceMessage(err error) (string, error) {
	var serviceErr *exception.ServiceError
	if errors.As(err, &serviceErr) {
		return serviceErr.Msg, nil
	}
	return "", err
}

// hutoolBlank Hutool StrUtil#isBlank：全部是空白字符（Character#isWhitespace、Character#isSpaceChar，以及
// U+FEFF、U+202A、U+0000、U+3164、U+2800、U+180E）。
func hutoolBlank(text string) bool {
	return strings.TrimFunc(text, func(r rune) bool {
		switch r {
		case '\ufeff', '\u202a', '\u0000', '\u3164', '\u2800', '\u180e':
			return true
		}
		return unicode.IsSpace(r) || unicode.In(r, unicode.Zs, unicode.Zl, unicode.Zp)
	}) == ""
}
