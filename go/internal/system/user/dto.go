package user

import (
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/dept"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/permission"
	"yudao-server-family/go/internal/system/post"
)

func init() {
	web.RegisterPattern("user_username", `^[a-zA-Z0-9]{4,30}$`)
}

// UserSaveReqVO 管理后台 - 用户创建/修改 Request VO。
type UserSaveReqVO struct {
	ID       *int64  `json:"id"`
	Username *string `json:"username" validate:"notblank,user_username,length=4-30" msg:"notblank=用户账号不能为空;user_username=用户账号由 数字、字母 组成;length=用户账号长度为 4-30 个字符"`
	Nickname *string `json:"nickname" validate:"omitnil,length=0-30" msg:"length=用户昵称长度不能超过30个字符"`
	Remark   *string `json:"remark"`
	DeptID   *int64  `json:"deptId"`
	PostIDs  []int64 `json:"postIds" nulls:"PostIDsHasNull"`
	Email    *string `json:"email" validate:"omitnil,email,length=0-50" msg:"email=邮箱格式不正确;length=邮箱长度不能超过 50 个字符"`
	Mobile   *string `json:"mobile" validate:"omitnil,mobile" msg:"mobile=手机号格式不正确"`
	Sex      *int32  `json:"sex"`
	Avatar   *string `json:"avatar"`
	Password *string `json:"password" validate:"omitnil,length=4-16" msg:"length=密码长度为 4-16 位"`
	// PostIDsHasNull postIds 含 null 成员：Java validatePostList 先遍历到 null（HashSet 里排第一），报「当前岗位不存在」
	PostIDsHasNull bool `json:"-"`
}

// Check 对应 Java @AssertTrue isPasswordValid：创建时密码不能为空。
func (r *UserSaveReqVO) Check() string {
	if r.ID == nil && (r.Password == nil || *r.Password == "") {
		return "密码不能为空"
	}
	return ""
}

// UserUpdatePasswordReqVO 管理后台 - 用户更新密码 Request VO。
type UserUpdatePasswordReqVO struct {
	ID       *int64  `json:"id" validate:"required" msg:"required=用户编号不能为空"`
	Password *string `json:"password" validate:"notempty,length=4-16" msg:"notempty=密码不能为空;length=密码长度为 4-16 位"`
}

// UserUpdateStatusReqVO 管理后台 - 用户更新状态 Request VO（status 另有 @InDict(common_status)，由 handler 查字典校验）。
type UserUpdateStatusReqVO struct {
	ID     *int64 `json:"id" validate:"required" msg:"required=角色编号不能为空"`
	Status *int32 `json:"status" validate:"required,oneof=0 1" msg:"required=状态不能为空;oneof=修改状态必须是 [0, 1]"`
}

// UserPageReqVO 管理后台 - 用户分页 Request VO（@Valid）。
type UserPageReqVO struct {
	Page       web.PageParam
	Username   *string
	Mobile     *string
	Status     *int32
	CreateTime web.TimeRange
	DeptID     *int64
	RoleID     *int64
}

// UserRespVO 管理后台 - 用户信息 Response VO。
type UserRespVO struct {
	ID         web.Long   `json:"id"`
	Username   string     `json:"username"`
	Nickname   string     `json:"nickname"`
	Remark     *string    `json:"remark"`
	DeptID     *web.Long  `json:"deptId"`
	DeptName   *string    `json:"deptName"`
	PostIDs    []web.Long `json:"postIds"`
	Email      *string    `json:"email"`
	Mobile     *string    `json:"mobile"`
	Sex        *int       `json:"sex"`
	Avatar     *string    `json:"avatar"`
	Status     int        `json:"status"`
	LoginIP    *string    `json:"loginIp"`
	LoginDate  *web.Time  `json:"loginDate"`
	CreateTime web.Time   `json:"createTime"`
}

// RespOf UserConvert#convert(user, dept)。
func RespOf(row model.AdminUser, depts map[int64]model.Dept) UserRespVO {
	resp := UserRespVO{
		ID: web.Long(row.ID), Username: row.Username, Nickname: row.Nickname, Remark: row.Remark,
		DeptID: web.LongPtr(row.DeptID), PostIDs: web.LongSet(row.PostIDs), Email: row.Email, Mobile: row.Mobile,
		Sex: row.Sex, Avatar: row.Avatar, Status: row.Status, LoginIP: row.LoginIP, LoginDate: web.TimePtr(row.LoginDate),
		CreateTime: web.Time(row.CreateTime),
	}
	if row.DeptID != nil {
		if found, ok := depts[*row.DeptID]; ok {
			resp.DeptName = &found.Name
		}
	}
	return resp
}

// UserSimpleRespVO 管理后台 - 用户精简信息 Response VO。
type UserSimpleRespVO struct {
	ID       web.Long  `json:"id"`
	Nickname string    `json:"nickname"`
	Avatar   *string   `json:"avatar"`
	Sex      *int      `json:"sex"`
	DeptID   *web.Long `json:"deptId"`
	DeptName *string   `json:"deptName"`
}

// SimpleOf UserConvert#convertSimpleList 的单个元素。
func SimpleOf(row model.AdminUser, depts map[int64]model.Dept) UserSimpleRespVO {
	resp := UserSimpleRespVO{ID: web.Long(row.ID), Nickname: row.Nickname, Avatar: row.Avatar, Sex: row.Sex, DeptID: web.LongPtr(row.DeptID)}
	if row.DeptID != nil {
		if found, ok := depts[*row.DeptID]; ok {
			resp.DeptName = &found.Name
		}
	}
	return resp
}

// UserProfileRespVO 管理后台 - 用户个人中心信息 Response VO。
type UserProfileRespVO struct {
	ID         web.Long                      `json:"id"`
	Username   string                        `json:"username"`
	Nickname   string                        `json:"nickname"`
	Email      *string                       `json:"email"`
	Mobile     *string                       `json:"mobile"`
	Sex        *int                          `json:"sex"`
	Avatar     *string                       `json:"avatar"`
	LoginIP    *string                       `json:"loginIp"`
	LoginDate  *web.Time                     `json:"loginDate"`
	CreateTime web.Time                      `json:"createTime"`
	Roles      []permission.RoleSimpleRespVO `json:"roles"`
	Dept       *dept.DeptSimpleRespVO        `json:"dept"`
	Posts      []post.PostSimpleRespVO       `json:"posts"`
}

// UserProfileUpdateReqVO 管理后台 - 用户个人信息更新 Request VO。
type UserProfileUpdateReqVO struct {
	Nickname *string `json:"nickname" validate:"omitnil,length=0-30" msg:"length=用户昵称长度不能超过 30 个字符"`
	Email    *string `json:"email" validate:"omitnil,email,length=0-50" msg:"email=邮箱格式不正确;length=邮箱长度不能超过 50 个字符"`
	Mobile   *string `json:"mobile" validate:"omitnil,length=11-11" msg:"length=手机号长度必须 11 位"`
	Sex      *int32  `json:"sex"`
	Avatar   *string `json:"avatar" validate:"omitnil,url" msg:"url=头像地址格式不正确"`
}

// UserProfileUpdatePasswordReqVO 管理后台 - 用户个人中心更新密码 Request VO。
type UserProfileUpdatePasswordReqVO struct {
	OldPassword *string `json:"oldPassword" validate:"notempty,length=4-16" msg:"notempty=旧密码不能为空;length=密码长度为 4-16 位"`
	NewPassword *string `json:"newPassword" validate:"notempty,length=4-16" msg:"notempty=新密码不能为空;length=密码长度为 4-16 位"`
}
