package client

import (
	"context"
	"strings"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/common/util/json"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

func (s *Service) query(ctx context.Context) *gorm.DB {
	return db.NotDeleted(s.db.WithContext(ctx).Table(model.TableOAuth2Client), model.TableOAuth2Client)
}

// CreateOAuth2Client OAuth2ClientServiceImpl#createOAuth2Client：先查 client_id 是否已被占用，再按请求的字段照写
// （BeanUtils 同名复制，含 id）。
func (s *Service) CreateOAuth2Client(ctx context.Context, operator *int64, req *OAuth2ClientSaveReqVO) (int64, error) {
	if err := s.validateClientIDExists(ctx, nil, *req.ClientID); err != nil {
		return 0, err
	}
	row := &model.OAuth2Client{
		ClientID: *req.ClientID, Secret: *req.Secret, Name: *req.Name, Logo: *req.Logo, Description: req.Description,
		Status: int(*req.Status), AccessTokenValiditySeconds: int(*req.AccessTokenValiditySeconds),
		RefreshTokenValiditySeconds: int(*req.RefreshTokenValiditySeconds),
		RedirectURIs:                encodeList(req.RedirectURIs), AuthorizedGrantTypes: encodeList(req.AuthorizedGrantTypes),
		Scopes: encodeList(req.Scopes), AutoApproveScopes: encodeList(req.AutoApproveScopes),
		Authorities: encodeList(req.Authorities), ResourceIDs: encodeList(req.ResourceIDs),
		AdditionalInformation: req.AdditionalInformation,
	}
	if req.ID != nil {
		row.ID = *req.ID
	}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableOAuth2Client, row, operator); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateOAuth2Client OAuth2ClientServiceImpl#updateOAuth2Client：id 为 null 时 selectById 查不到，报不存在；
// updateById 只写非 null 的字段（列表为 null 时不改，空数组写 `[]`）。
func (s *Service) UpdateOAuth2Client(ctx context.Context, operator *int64, req *OAuth2ClientSaveReqVO) error {
	if req.ID == nil {
		return exception.New(enums.OAuth2ClientNotExists)
	}
	if err := s.validateOAuth2ClientExists(ctx, *req.ID); err != nil {
		return err
	}
	if err := s.validateClientIDExists(ctx, req.ID, *req.ClientID); err != nil {
		return err
	}
	values := map[string]any{
		"client_id": *req.ClientID, "secret": *req.Secret, "name": *req.Name, "logo": *req.Logo, "status": *req.Status,
		"access_token_validity_seconds":  *req.AccessTokenValiditySeconds,
		"refresh_token_validity_seconds": *req.RefreshTokenValiditySeconds,
	}
	db.SetIfNotNil(values, "description", req.Description)
	db.SetIfNotNil(values, "redirect_uris", encodeList(req.RedirectURIs))
	db.SetIfNotNil(values, "authorized_grant_types", encodeList(req.AuthorizedGrantTypes))
	db.SetIfNotNil(values, "scopes", encodeList(req.Scopes))
	db.SetIfNotNil(values, "auto_approve_scopes", encodeList(req.AutoApproveScopes))
	db.SetIfNotNil(values, "authorities", encodeList(req.Authorities))
	db.SetIfNotNil(values, "resource_ids", encodeList(req.ResourceIDs))
	db.SetIfNotNil(values, "additional_information", req.AdditionalInformation)
	_, err := db.Updates(s.query(ctx).Where("id = ?", *req.ID), values, operator)
	return err
}

// DeleteOAuth2Client OAuth2ClientServiceImpl#deleteOAuth2Client：先校验存在，逻辑删除同时写 updater 与 update_time。
func (s *Service) DeleteOAuth2Client(ctx context.Context, id int64, operator *int64) error {
	if err := s.validateOAuth2ClientExists(ctx, id); err != nil {
		return err
	}
	_, err := db.MarkDeletedBy(s.query(ctx).Where("id = ?", id), model.TableOAuth2Client, operator)
	return err
}

// DeleteOAuth2ClientList OAuth2ClientServiceImpl#deleteOAuth2ClientList：deleteByIds，不校验存在。
func (s *Service) DeleteOAuth2ClientList(ctx context.Context, ids []int64, operator *int64) error {
	_, err := db.MarkDeletedBy(s.query(ctx).Where("id IN ?", ids), model.TableOAuth2Client, operator)
	return err
}

// GetOAuth2Client OAuth2ClientServiceImpl#getOAuth2Client。
func (s *Service) GetOAuth2Client(ctx context.Context, id int64) (*model.OAuth2Client, error) {
	var rows []model.OAuth2Client
	if err := s.query(ctx).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil || len(rows) == 0 {
		return nil, err
	}
	return &rows[0], nil
}

// GetOAuth2ClientPage OAuth2ClientMapper#selectPage：name 模糊、status 精确，按 id 倒序。
func (s *Service) GetOAuth2ClientPage(ctx context.Context, req *OAuth2ClientPageReqVO) (web.PageResult[OAuth2ClientRespVO], error) {
	var rows []model.OAuth2Client
	total, err := web.Paginate(func() *gorm.DB {
		return db.EqIfPresent(db.LikeIfPresent(s.query(ctx), "name", req.Name), "status", req.Status)
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[OAuth2ClientRespVO]{}, err
	}
	list := make([]OAuth2ClientRespVO, 0, len(rows))
	for _, row := range rows {
		resp, err := RespOf(row)
		if err != nil {
			return web.PageResult[OAuth2ClientRespVO]{}, err
		}
		list = append(list, resp)
	}
	return web.PageResult[OAuth2ClientRespVO]{List: list, Total: web.Long(total)}, nil
}

func (s *Service) validateOAuth2ClientExists(ctx context.Context, id int64) error {
	found, err := s.GetOAuth2Client(ctx, id)
	if err != nil {
		return err
	}
	if found == nil {
		return exception.New(enums.OAuth2ClientNotExists)
	}
	return nil
}

// validateClientIDExists OAuth2ClientServiceImpl#validateClientIdExists：selectByClientId 查到另一条（或新建时查到任何一条）
// 即报编号已存在。库里同一 client_id 有多行时取第一行（Java selectOne 报系统异常，见第 14 节）。
func (s *Service) validateClientIDExists(ctx context.Context, id *int64, clientID string) error {
	var rows []model.OAuth2Client
	if err := s.query(ctx).Where("client_id = ?", clientID).Order("id").Limit(1).Find(&rows).Error; err != nil {
		return err
	}
	if len(rows) == 0 {
		return nil
	}
	if id == nil || rows[0].ID != *id {
		return exception.New(enums.OAuth2ClientExists)
	}
	return nil
}

// encodeList JacksonTypeHandler 写 `List<String>`：null 为 NULL，否则 Jackson 数组（null 成员写 null）。
func encodeList(list []*string) *string {
	if list == nil {
		return nil
	}
	var builder strings.Builder
	builder.WriteByte('[')
	for i, item := range list {
		if i > 0 {
			builder.WriteByte(',')
		}
		if item == nil {
			builder.WriteString("null")
			continue
		}
		json.WriteString(&builder, *item)
	}
	builder.WriteByte(']')
	text := builder.String()
	return &text
}
