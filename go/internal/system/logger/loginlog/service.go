// Package loginlog 登录日志，对应 Java LoginLogServiceImpl#createLoginLog。
package loginlog

import (
	"context"
	"strconv"
	"time"
	"unicode/utf8"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/model"
)

// CreateReq 对应 LoginLogCreateReqDTO。
type CreateReq struct {
	LogType   int64
	UserID    *int64
	UserType  int
	Username  string
	Result    int
	UserIP    string
	UserAgent string
	// Operator 当前请求的登录用户（DefaultDBFieldHandler 取 SecurityFrameworkUtils.getLoginUserId()），
	// 写入 creator、updater；匿名请求（如登录）为 nil。
	Operator *int64
}

// Service 登录日志服务。
type Service struct {
	db *gorm.DB
}

// NewService 构造登录日志服务。
func NewService(gdb *gorm.DB) *Service {
	return &Service{db: gdb}
}

// CreateLoginLog 立即落库（登录流程不在事务里，后续失败也保留日志，与 Java 一致）。
// trace_id 为空串：没有接入链路追踪，与 Java 未挂 SkyWalking 时一致。
func (s *Service) CreateLoginLog(ctx context.Context, scope tenant.Scope, req CreateReq) error {
	tenantID, err := scope.InsertID()
	if err != nil {
		return err
	}
	now := time.Now()
	row := model.LoginLog{
		LogType:    req.LogType,
		UserType:   req.UserType,
		Username:   truncate(req.Username, 50),
		Result:     req.Result,
		UserIP:     truncate(req.UserIP, 50),
		UserAgent:  truncate(req.UserAgent, 512),
		CreateTime: now,
		UpdateTime: now,
		TenantID:   tenantID,
	}
	if req.UserID != nil {
		row.UserID = *req.UserID
	}
	tx := s.db.WithContext(ctx)
	if req.Operator != nil {
		operator := strconv.FormatInt(*req.Operator, 10)
		row.Creator, row.Updater = &operator, &operator
	} else {
		// MyBatis-Plus 不插入为 null 的字段，creator、updater 取列默认值
		tx = tx.Omit("creator", "updater")
	}
	return db.Insert(tx, model.TableLoginLog, &row)
}

// truncate 按字符截断到列宽，避免超长的账号或 User-Agent 让日志写入失败。
func truncate(value string, limit int) string {
	if utf8.RuneCountInString(value) <= limit {
		return value
	}
	return string([]rune(value)[:limit])
}
