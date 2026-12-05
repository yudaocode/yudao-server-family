package permission

import (
	"slices"
	"testing"

	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

func TestFilterDisableMenus(t *testing.T) {
	menus := []model.Menu{
		{ID: 1, ParentID: enums.MenuIDRoot, Status: enums.StatusEnable},
		{ID: 2, ParentID: 1, Status: enums.StatusEnable},
		{ID: 3, ParentID: enums.MenuIDRoot, Status: enums.StatusDisable},
		{ID: 4, ParentID: 3, Status: enums.StatusEnable},
		{ID: 5, ParentID: 4, Status: enums.StatusEnable},
		{ID: 6, ParentID: 99, Status: enums.StatusEnable},
		{ID: 7, ParentID: 8, Status: enums.StatusEnable},
		{ID: 8, ParentID: 7, Status: enums.StatusEnable},
		{ID: 9, ParentID: 2, Status: enums.StatusEnable},
	}
	var ids []int64
	for _, menu := range FilterDisableMenus(menus) {
		ids = append(ids, menu.ID)
	}
	// 3 自身禁用；4、5 祖先禁用；6 父菜单不在列表；7、8 互为父节点（环）；1、2、9 保留且顺序不变
	if !slices.Equal(ids, []int64{1, 2, 9}) {
		t.Fatalf("FilterDisableMenus = %v", ids)
	}
}
