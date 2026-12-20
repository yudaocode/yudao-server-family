// Package post 岗位，对应 Java PostController、PostServiceImpl、PostMapper、UserPostMapper。
//
// system_post、system_user_post 继承 BaseDO（没有 @TenantIgnore），按租户隔离；不受部门数据权限约束。
package post

import (
	"context"
	"errors"
	"sort"

	"gorm.io/gorm"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// Service 岗位服务。
type Service struct {
	db *gorm.DB
}

// NewService 构造岗位服务。
func NewService(gdb *gorm.DB) *Service {
	return &Service{db: gdb}
}

func query(ctx context.Context, gdb *gorm.DB, ts tenant.Scope) *gorm.DB {
	return db.NotDeleted(ts.Table(gdb.WithContext(ctx), model.TablePost), model.TablePost)
}

func userPostQuery(ctx context.Context, gdb *gorm.DB, ts tenant.Scope) *gorm.DB {
	return db.NotDeleted(ts.Table(gdb.WithContext(ctx), model.TableUserPost), model.TableUserPost)
}

// firstOf 对应 Java 的 selectById 与按非主键条件的 selectOne：多于一行时返回 db.ErrTooManyResults（按系统异常）。
func firstOf(q *gorm.DB) (*model.Post, error) {
	return db.SelectOne[model.Post](q)
}

// errStatusNull Java 插入 status 为 null 的岗位时违反 NOT NULL，按系统异常返回。
var errStatusNull = errors.New("system_post.status 不能为 null")

// CreatePost PostServiceImpl#createPost。
func (s *Service) CreatePost(ctx context.Context, ts tenant.Scope, operator *int64, req *PostSaveReqVO) (int64, error) {
	if err := s.validatePostForCreateOrUpdate(ctx, ts, nil, *req.Name, *req.Code); err != nil {
		return 0, err
	}
	if req.Status == nil {
		return 0, errStatusNull
	}
	tenantID, err := ts.InsertID()
	if err != nil {
		return 0, err
	}
	row := &model.Post{ID: db.AutoID(req.ID), Name: *req.Name, Code: *req.Code, Sort: int(*req.Sort), Status: int(*req.Status), Remark: req.Remark, TenantID: tenantID}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TablePost, row, operator); err != nil {
		return 0, err
	}
	if err := db.CheckGeneratedKey(row.ID); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdatePost PostServiceImpl#updatePost：只写非 null 的字段。
func (s *Service) UpdatePost(ctx context.Context, ts tenant.Scope, operator *int64, req *PostSaveReqVO) error {
	if err := s.validatePostForCreateOrUpdate(ctx, ts, req.ID, *req.Name, *req.Code); err != nil {
		return err
	}
	if req.ID == nil {
		return nil
	}
	values := map[string]any{"name": *req.Name, "code": *req.Code, "sort": *req.Sort}
	db.SetIfNotNil(values, "status", req.Status)
	db.SetIfNotNil(values, "remark", req.Remark)
	_, err := db.Updates(query(ctx, s.db, ts).Where("id = ?", *req.ID), values, operator)
	return err
}

// DeletePost PostServiceImpl#deletePost。
func (s *Service) DeletePost(ctx context.Context, operator *int64, ts tenant.Scope, id int64) error {
	if err := s.validatePostExists(ctx, ts, &id); err != nil {
		return err
	}
	_, err := db.MarkDeletedBy(query(ctx, s.db, ts).Where("id = ?", id), model.TablePost, operator)
	return err
}

// DeletePostList PostServiceImpl#deletePostList：不校验是否存在。
func (s *Service) DeletePostList(ctx context.Context, operator *int64, ts tenant.Scope, ids []int64) error {
	_, err := db.MarkDeletedBy(query(ctx, s.db, ts).Where("id IN ?", ids), model.TablePost, operator)
	return err
}

func (s *Service) validatePostForCreateOrUpdate(ctx context.Context, ts tenant.Scope, id *int64, name, code string) error {
	if err := s.validatePostExists(ctx, ts, id); err != nil {
		return err
	}
	found, err := firstOf(query(ctx, s.db, ts).Where("name = ?", name))
	if err != nil {
		return err
	}
	if found != nil && (id == nil || found.ID != *id) {
		return exception.New(enums.PostNameDuplicate)
	}
	if found, err = firstOf(query(ctx, s.db, ts).Where("code = ?", code)); err != nil {
		return err
	}
	if found != nil && (id == nil || found.ID != *id) {
		return exception.New(enums.PostCodeDuplicate)
	}
	return nil
}

func (s *Service) validatePostExists(ctx context.Context, ts tenant.Scope, id *int64) error {
	if id == nil {
		return nil
	}
	found, err := s.GetPost(ctx, nil, ts, *id)
	if err != nil {
		return err
	}
	if found == nil {
		return exception.New(enums.PostNotFound)
	}
	return nil
}

// GetPost PostServiceImpl#getPost；tx 为 nil 时用连接池。
func (s *Service) GetPost(ctx context.Context, tx *gorm.DB, ts tenant.Scope, id int64) (*model.Post, error) {
	if tx == nil {
		tx = s.db
	}
	return firstOf(query(ctx, tx, ts).Where("id = ?", id))
}

// GetPostList PostServiceImpl#getPostList(ids)：按主键升序。
func (s *Service) GetPostList(ctx context.Context, tx *gorm.DB, ts tenant.Scope, ids []int64) ([]model.Post, error) {
	if len(ids) == 0 {
		return nil, nil
	}
	if tx == nil {
		tx = s.db
	}
	var rows []model.Post
	err := query(ctx, tx, ts).Where("id IN ?", ids).Order("id").Find(&rows).Error
	return rows, err
}

// GetSimplePostList 开启的岗位，按 sort 稳定排序（PostController#getSimplePostList）。
func (s *Service) GetSimplePostList(ctx context.Context, ts tenant.Scope) ([]model.Post, error) {
	var rows []model.Post
	err := query(ctx, s.db, ts).Where("status = ?", commonenums.StatusEnable).Order("id").Find(&rows).Error
	sort.SliceStable(rows, func(i, j int) bool { return rows[i].Sort < rows[j].Sort })
	return rows, err
}

// GetPostPage PostMapper#selectPage。
func (s *Service) GetPostPage(ctx context.Context, ts tenant.Scope, req *PostPageReqVO) (web.PageResult[PostRespVO], error) {
	var rows []model.Post
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(query(ctx, s.db, ts), "code", req.Code)
		q = db.LikeIfPresent(q, "name", req.Name)
		return db.EqIfPresent(q, "status", req.Status)
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[PostRespVO]{}, err
	}
	return web.MapPage(total, rows, RespOf), nil
}

// ValidatePostList PostServiceImpl#validatePostList：每个岗位存在且开启。
func (s *Service) ValidatePostList(ctx context.Context, tx *gorm.DB, ts tenant.Scope, ids []int64) error {
	posts, err := s.GetPostList(ctx, tx, ts, ids)
	if err != nil {
		return err
	}
	byID := make(map[int64]model.Post, len(posts))
	for _, item := range posts {
		byID[item.ID] = item
	}
	for _, id := range ids {
		found, ok := byID[id]
		if !ok {
			return exception.New(enums.PostNotFound)
		}
		if found.Status != commonenums.StatusEnable {
			return exception.New(enums.PostNotEnable, found.Name)
		}
	}
	return nil
}

// UserPostIDs UserPostMapper#selectListByUserId 的岗位编号（按主键顺序）。
func (s *Service) UserPostIDs(ctx context.Context, tx *gorm.DB, ts tenant.Scope, userID int64) ([]int64, error) {
	var ids []int64
	err := userPostQuery(ctx, tx, ts).Where("user_id = ?", userID).Order("id").Pluck("post_id", &ids).Error
	return ids, err
}

// InsertUserPosts UserPostMapper#insertBatch。
func (s *Service) InsertUserPosts(ctx context.Context, tx *gorm.DB, ts tenant.Scope, operator *int64, userID int64, postIDs []int64) error {
	tenantID, err := ts.InsertID()
	if err != nil {
		return err
	}
	for _, postID := range postIDs {
		row := &model.UserPost{UserID: userID, PostID: postID, TenantID: tenantID}
		if err := db.InsertRow(tx.WithContext(ctx), model.TableUserPost, row, operator); err != nil {
			return err
		}
	}
	return nil
}

// DeleteUserPosts UserPostMapper#deleteByUserIdAndPostId；postIDs 为 nil 时按 deleteByUserId 删除全部。
func (s *Service) DeleteUserPosts(ctx context.Context, tx *gorm.DB, ts tenant.Scope, userID int64, postIDs []int64) error {
	q := userPostQuery(ctx, tx, ts).Where("user_id = ?", userID)
	if postIDs != nil {
		if len(postIDs) == 0 {
			return nil
		}
		q = q.Where("post_id IN ?", postIDs)
	}
	_, err := db.MarkDeleted(q, model.TableUserPost)
	return err
}
