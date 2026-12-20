package db

import (
	"errors"

	"gorm.io/gorm"
)

// ErrTooManyResults MyBatis selectOne 查到多行时的 TooManyResultsException：按系统异常返回，不带查询条件与原值。
var ErrTooManyResults = errors.New("Expected one result (or null) to be returned by selectOne(), but found: 2")

// SelectOne 对应 MyBatis-Plus BaseMapper#selectOne（3.5.18.1 默认 throwEx = true）：没有行返回 nil，多于一行返回
// ErrTooManyResults。用于 Java 按非主键条件 selectOne 的查重与读取（名称、编码、key 等列没有唯一索引，
// 库里可能留有 Java 或直接写库产生的重复行）。
func SelectOne[T any](query *gorm.DB) (*T, error) {
	var rows []T
	if err := query.Order("id").Limit(2).Find(&rows).Error; err != nil {
		return nil, err
	}
	switch len(rows) {
	case 0:
		return nil, nil
	case 1:
		return &rows[0], nil
	default:
		return nil, ErrTooManyResults
	}
}
