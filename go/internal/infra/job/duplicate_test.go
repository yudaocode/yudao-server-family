package job

import (
	"context"
	"errors"
	"testing"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/db/dbtest"
	"yudao-server-family/go/internal/infra/enums"
)

// JobMapper#selectByHandlerName 是 selectOne：一行时报处理器已存在，多行时按系统异常。
func TestValidateHandlerUniqueRejectsDuplicateRows(t *testing.T) {
	if err := validateHandlerUnique(context.Background(), dbtest.WithIDs(t, 1, 2), "demoJob", 0); !errors.Is(err, db.ErrTooManyResults) {
		t.Errorf("多行应按系统异常，得到 %v", err)
	}
	var service *exception.ServiceError
	err := validateHandlerUnique(context.Background(), dbtest.WithIDs(t, 1), "demoJob", 0)
	if !errors.As(err, &service) || service.Code != enums.JobHandlerExists.Code {
		t.Errorf("已有一行时应报处理器已存在，得到 %v", err)
	}
}
