package notify

import (
	"context"
	"errors"
	"time"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
)

func messageQuery(ctx context.Context, gdb *gorm.DB, ts tenant.Scope) *gorm.DB {
	return db.NotDeleted(ts.Table(gdb.WithContext(ctx), model.TableNotifyMessage), model.TableNotifyMessage)
}

// GetNotifyMessage NotifyMessageServiceImpl#getNotifyMessage。
func (s *Service) GetNotifyMessage(ctx context.Context, ts tenant.Scope, id int64) (*model.NotifyMessage, error) {
	var rows []model.NotifyMessage
	if err := messageQuery(ctx, s.db, ts).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil || len(rows) == 0 {
		return nil, err
	}
	return &rows[0], nil
}

// GetNotifyMessagePage NotifyMessageMapper#selectPage(NotifyMessagePageReqVO)。
func (s *Service) GetNotifyMessagePage(ctx context.Context, ts tenant.Scope, req *NotifyMessagePageReqVO) (web.PageResult[NotifyMessageRespVO], error) {
	return s.messagePage(func() *gorm.DB {
		q := db.EqIfPresent(messageQuery(ctx, s.db, ts), "user_id", req.UserID)
		q = db.EqIfPresent(q, "user_type", req.UserType)
		q = db.LikeIfPresent(q, "template_code", req.TemplateCode)
		q = db.EqIfPresent(q, "template_type", req.TemplateType)
		return db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
	}, req.Page)
}

// GetMyNotifyMessagePage NotifyMessageMapper#selectPage(NotifyMessageMyPageReqVO, userId, userType)。
func (s *Service) GetMyNotifyMessagePage(ctx context.Context, ts tenant.Scope, req *NotifyMessageMyPageReqVO, userID int64, userType int) (web.PageResult[NotifyMessageRespVO], error) {
	return s.messagePage(func() *gorm.DB {
		var readStatus *db.Bit
		if req.ReadStatus != nil {
			bit := db.Bit(*req.ReadStatus)
			readStatus = &bit
		}
		q := db.EqIfPresent(messageQuery(ctx, s.db, ts), "read_status", readStatus)
		q = db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
		return q.Where("user_id = ? AND user_type = ?", userID, userType)
	}, req.Page)
}

func (s *Service) messagePage(build func() *gorm.DB, page web.PageParam) (web.PageResult[NotifyMessageRespVO], error) {
	var rows []model.NotifyMessage
	total, err := web.Paginate(build, "id DESC", page, &rows)
	if err != nil {
		return web.PageResult[NotifyMessageRespVO]{}, err
	}
	list, err := messageResps(rows)
	if err != nil {
		return web.PageResult[NotifyMessageRespVO]{}, err
	}
	return web.PageResult[NotifyMessageRespVO]{List: list, Total: web.Long(total)}, nil
}

// errLimitNegative BaseMapperX#selectListLimitN 对负数抛 IllegalArgumentException（系统异常）。
var errLimitNegative = errors.New("limit 不能为负数")

// GetUnreadNotifyMessageList NotifyMessageMapper#selectUnreadListByUserIdAndUserType：size 为 0 时直接返回空列表。
func (s *Service) GetUnreadNotifyMessageList(ctx context.Context, ts tenant.Scope, userID int64, userType int, size int32) ([]NotifyMessageRespVO, error) {
	if size < 0 {
		return nil, errLimitNegative
	}
	if size == 0 {
		return []NotifyMessageRespVO{}, nil
	}
	var rows []model.NotifyMessage
	err := messageQuery(ctx, s.db, ts).Where("user_id = ? AND user_type = ? AND read_status = ?", userID, userType, db.Bit(false)).
		Order("id DESC").Limit(int(size)).Find(&rows).Error
	if err != nil {
		return nil, err
	}
	return messageResps(rows)
}

// GetUnreadNotifyMessageCount NotifyMessageMapper#selectUnreadCountByUserIdAndUserType。
func (s *Service) GetUnreadNotifyMessageCount(ctx context.Context, ts tenant.Scope, userID int64, userType int) (int64, error) {
	var count int64
	err := messageQuery(ctx, s.db, ts).Where("read_status = ? AND user_id = ? AND user_type = ?", db.Bit(false), userID, userType).
		Count(&count).Error
	return count, err
}

// ErrReadIDsEmpty updateListRead 的 `in(id, ids)` 对空集合（`ids=`）生成 `IN ()`，数据库报语法错误（系统异常）。
var ErrReadIDsEmpty = errors.New("标记已读的编号集合为空，生成的 IN () 语法错误")

// UpdateNotifyMessageRead NotifyMessageMapper#updateListRead(ids, userId, userType)：只改当前用户未读的消息；null 成员
// 匹配不到行。
func (s *Service) UpdateNotifyMessageRead(ctx context.Context, ts tenant.Scope, operator *int64, ids []int64, userID int64, userType int) error {
	return s.markRead(messageQuery(ctx, s.db, ts).Where("id IN ?", ids), operator, userID, userType)
}

// UpdateAllNotifyMessageRead NotifyMessageMapper#updateListRead(userId, userType)。
func (s *Service) UpdateAllNotifyMessageRead(ctx context.Context, ts tenant.Scope, operator *int64, userID int64, userType int) error {
	return s.markRead(messageQuery(ctx, s.db, ts), operator, userID, userType)
}

func (s *Service) markRead(q *gorm.DB, operator *int64, userID int64, userType int) error {
	q = q.Where("user_id = ? AND user_type = ? AND read_status = ?", userID, userType, db.Bit(false))
	_, err := db.Updates(q, map[string]any{"read_status": db.Bit(true), "read_time": time.Now()}, operator)
	return err
}
