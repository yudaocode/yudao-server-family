// Package notice 通知公告，对应 Java NoticeController、NoticeServiceImpl、NoticeMapper。
//
// system_notice 继承 BaseDO（没有 @TenantIgnore），按租户隔离。推送（/system/notice/push）经 infra 的 WebSocketSenderAPI、SseSenderAPI，见 handler.go。
package notice

import (
	"context"
	"errors"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// Service 通知公告服务。
type Service struct {
	db *gorm.DB
}

// NewService 构造通知公告服务。
func NewService(gdb *gorm.DB) *Service {
	return &Service{db: gdb}
}

func query(ctx context.Context, gdb *gorm.DB, ts tenant.Scope) *gorm.DB {
	return db.NotDeleted(ts.Table(gdb.WithContext(ctx), model.TableNotice), model.TableNotice)
}

// CreateNotice NoticeServiceImpl#createNotice：请求里的字段照写（BeanUtils 同名复制，含 id）；status 为 null 时取列默认值 0，
// 金仓允许空正文，创建时统一按 MySQL、PostgreSQL 的非空约束返回系统异常。
func (s *Service) CreateNotice(ctx context.Context, ts tenant.Scope, operator *int64, req *NoticeSaveReqVO) (int64, error) {
	tenantID, err := ts.InsertID()
	if err != nil {
		return 0, err
	}
	if req.Content == nil {
		return 0, errors.New("system_notice.content 不能为 null")
	}
	row := &model.Notice{
		ID: explicitID(req.ID), Title: *req.Title, Type: int(*req.Type), Content: req.Content, Status: intPtr(req.Status),
		TenantID: tenantID,
	}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableNotice, row, operator); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateNotice NoticeServiceImpl#updateNotice：id 为 null 时跳过存在校验，updateById 也不更新任何行；只写非 null 的字段。
func (s *Service) UpdateNotice(ctx context.Context, ts tenant.Scope, operator *int64, req *NoticeSaveReqVO) error {
	if req.ID == nil {
		return nil
	}
	if err := s.validateNoticeExists(ctx, ts, *req.ID); err != nil {
		return err
	}
	values := map[string]any{"title": *req.Title, "type": *req.Type}
	db.SetIfNotNil(values, "content", req.Content)
	db.SetIfNotNil(values, "status", req.Status)
	_, err := db.Updates(query(ctx, s.db, ts).Where("id = ?", *req.ID), values, operator)
	return err
}

// DeleteNotice NoticeServiceImpl#deleteNotice：deleteById 逻辑删除，同时写 updater 与 update_time。
func (s *Service) DeleteNotice(ctx context.Context, ts tenant.Scope, id int64, operator *int64) error {
	if err := s.validateNoticeExists(ctx, ts, id); err != nil {
		return err
	}
	_, err := db.MarkDeletedBy(query(ctx, s.db, ts).Where("id = ?", id), model.TableNotice, operator)
	return err
}

// DeleteNoticeList NoticeServiceImpl#deleteNoticeList：deleteByIds，不校验是否存在，同时写 updater 与 update_time。
func (s *Service) DeleteNoticeList(ctx context.Context, ts tenant.Scope, ids []int64, operator *int64) error {
	_, err := db.MarkDeletedBy(query(ctx, s.db, ts).Where("id IN ?", ids), model.TableNotice, operator)
	return err
}

// GetNotice NoticeServiceImpl#getNotice。
func (s *Service) GetNotice(ctx context.Context, ts tenant.Scope, id int64) (*model.Notice, error) {
	var rows []model.Notice
	if err := query(ctx, s.db, ts).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil || len(rows) == 0 {
		return nil, err
	}
	return &rows[0], nil
}

// GetNoticePage NoticeMapper#selectPage。
func (s *Service) GetNoticePage(ctx context.Context, ts tenant.Scope, req *NoticePageReqVO) (web.PageResult[NoticeRespVO], error) {
	var rows []model.Notice
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(query(ctx, s.db, ts), "title", req.Title)
		return db.EqIfPresent(q, "status", req.Status)
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[NoticeRespVO]{}, err
	}
	return web.MapPage(total, rows, RespOf), nil
}

func (s *Service) validateNoticeExists(ctx context.Context, ts tenant.Scope, id int64) error {
	found, err := s.GetNotice(ctx, ts, id)
	if err != nil {
		return err
	}
	if found == nil {
		return exception.New(enums.NoticeNotFound)
	}
	return nil
}

// explicitID 请求里的 id：null 时为 0，由数据库自增（MySQL 对 0 同样自增）。
func explicitID(id *int64) int64 {
	if id == nil {
		return 0
	}
	return *id
}

func intPtr(value *int32) *int {
	if value == nil {
		return nil
	}
	v := int(*value)
	return &v
}
