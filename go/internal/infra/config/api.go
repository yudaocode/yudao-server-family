package config

import "context"

// API ConfigApiImpl：infra 对 system 公开的参数配置读取（internal/infra/api.ConfigAPI）。
type API struct {
	service *Service
}

// NewAPI 构造参数配置的对外读取。
func NewAPI(service *Service) *API {
	return &API{service: service}
}

// GetConfigValueByKey ConfigApiImpl#getConfigValueByKey：配置不存在时返回 nil。
func (a *API) GetConfigValueByKey(ctx context.Context, key string) (*string, error) {
	found, err := a.service.GetConfigByKey(ctx, key)
	if err != nil || found == nil {
		return nil, err
	}
	return &found.Value, nil
}
