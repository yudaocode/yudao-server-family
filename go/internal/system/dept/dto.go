package dept

import (
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
)

// DeptSaveReqVO 管理后台 - 部门创建/修改 Request VO。
type DeptSaveReqVO struct {
	ID           *int64  `json:"id"`
	Name         *string `json:"name" validate:"notblank,length=0-30" msg:"notblank=部门名称不能为空;length=部门名称长度不能超过 30 个字符"`
	ParentID     *int64  `json:"parentId"`
	Sort         *int32  `json:"sort" validate:"required" msg:"required=显示顺序不能为空"`
	LeaderUserID *int64  `json:"leaderUserId"`
	Phone        *string `json:"phone" validate:"omitnil,length=0-11" msg:"length=联系电话长度不能超过11个字符"`
	Email        *string `json:"email" validate:"omitnil,email,length=0-50" msg:"email=邮箱格式不正确;length=邮箱长度不能超过 50 个字符"`
	Status       *int32  `json:"status" validate:"required,oneof=0 1" msg:"required=状态不能为空;oneof=修改状态必须是 [0, 1]"`
}

// parentID DeptServiceImpl 里 parentId 为 null 时按根部门处理。
func (r *DeptSaveReqVO) parentID() int64 {
	if r.ParentID == nil {
		return model.DeptParentIDRoot
	}
	return *r.ParentID
}

// DeptRespVO 管理后台 - 部门信息 Response VO。
type DeptRespVO struct {
	ID           web.Long  `json:"id"`
	Name         string    `json:"name"`
	ParentID     web.Long  `json:"parentId"`
	Sort         int       `json:"sort"`
	LeaderUserID *web.Long `json:"leaderUserId"`
	Phone        *string   `json:"phone"`
	Email        *string   `json:"email"`
	Status       int       `json:"status"`
	CreateTime   web.Time  `json:"createTime"`
}

// RespOf DeptDO 转 DeptRespVO。
func RespOf(row model.Dept) DeptRespVO {
	return DeptRespVO{
		ID: web.Long(row.ID), Name: row.Name, ParentID: web.Long(row.ParentID), Sort: row.Sort,
		LeaderUserID: web.LongPtr(row.LeaderUserID), Phone: row.Phone, Email: row.Email, Status: row.Status,
		CreateTime: web.Time(row.CreateTime),
	}
}

// DeptSimpleRespVO 管理后台 - 部门精简信息 Response VO。
type DeptSimpleRespVO struct {
	ID       web.Long `json:"id"`
	Name     string   `json:"name"`
	ParentID web.Long `json:"parentId"`
}

// SimpleOf DeptDO 转 DeptSimpleRespVO。
func SimpleOf(row model.Dept) DeptSimpleRespVO {
	return DeptSimpleRespVO{ID: web.Long(row.ID), Name: row.Name, ParentID: web.Long(row.ParentID)}
}
