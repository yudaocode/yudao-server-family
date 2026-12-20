package ip

// AreaTypeEnum：地区类型。
const (
	AreaTypeCountry  = 1 // 国家
	AreaTypeProvince = 2 // 省份
	AreaTypeCity     = 3 // 城市
	AreaTypeDistrict = 4 // 地区，县、镇、区等
)

// areaTypeCount AreaTypeEnum 的取值个数（国家、省份、城市、地区），format 用它防止死循环。
const areaTypeCount = 4
