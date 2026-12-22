// Package captcha 管理后台 - 验证码，对应 Java CaptchaController（@PermitAll + @TenantIgnore），
// 返回 AJ-Captcha 原生的 ResponseModel，不包 CommonResult。引擎在 framework/captcha。
package captcha

import (
	"net/http"

	"github.com/gin-gonic/gin"

	engine "yudao-server-family/go/internal/framework/captcha"
	"yudao-server-family/go/internal/framework/web"
)

// CaptchaVO AJ CaptchaVO：请求里读取标量字段，未知字段忽略；输出字段顺序与 Java 声明一致，空值输出 null。
type CaptchaVO struct {
	CaptchaID           *string   `json:"captchaId"`
	ProjectCode         *string   `json:"projectCode"`
	CaptchaType         *string   `json:"captchaType"`
	CaptchaOriginalPath *string   `json:"captchaOriginalPath"`
	CaptchaFontType     *string   `json:"captchaFontType"`
	CaptchaFontSize     *int32    `json:"captchaFontSize"`
	SecretKey           *string   `json:"secretKey"`
	OriginalImageBase64 *string   `json:"originalImageBase64"`
	Point               any       `json:"point"`
	JigsawImageBase64   *string   `json:"jigsawImageBase64"`
	WordList            []string  `json:"wordList"`
	PointList           any       `json:"pointList"`
	PointJSON           *string   `json:"pointJson"`
	Token               *string   `json:"token"`
	Result              bool      `json:"result"`
	CaptchaVerification *string   `json:"captchaVerification"`
	ClientUID           *string   `json:"clientUid"`
	Ts                  *web.Long `json:"ts"`
	BrowserInfo         *string   `json:"browserInfo"`
}

// captchaRequest 请求体里会用到的字段（point、pointList 等结构字段不读取）。
type captchaRequest struct {
	CaptchaID           *string `json:"captchaId"`
	ProjectCode         *string `json:"projectCode"`
	CaptchaType         *string `json:"captchaType"`
	CaptchaOriginalPath *string `json:"captchaOriginalPath"`
	CaptchaFontType     *string `json:"captchaFontType"`
	CaptchaFontSize     *int32  `json:"captchaFontSize"`
	SecretKey           *string `json:"secretKey"`
	OriginalImageBase64 *string `json:"originalImageBase64"`
	JigsawImageBase64   *string `json:"jigsawImageBase64"`
	PointJSON           *string `json:"pointJson"`
	Token               *string `json:"token"`
	Result              *bool   `json:"result"`
	CaptchaVerification *string `json:"captchaVerification"`
	ClientUID           *string `json:"clientUid"`
	Ts                  *int64  `json:"ts"`
}

// ResponseModel AJ ResponseModel：{repCode, repMsg, repData, success}，HTTP 200。
type ResponseModel struct {
	RepCode string     `json:"repCode"`
	RepMsg  *string    `json:"repMsg"`
	RepData *CaptchaVO `json:"repData"`
	Success bool       `json:"success"`
}

func successData(data *CaptchaVO) ResponseModel {
	return ResponseModel{RepCode: "0000", RepData: data, Success: true}
}

func failure(rep *engine.RepError) ResponseModel {
	msg := rep.Msg
	return ResponseModel{RepCode: rep.Code, RepMsg: &msg}
}

// Handler 验证码 handler。
type Handler struct {
	engine *engine.Engine
}

// NewHandler 构造验证码 handler。
func NewHandler(e *engine.Engine) *Handler {
	return &Handler{engine: e}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/system/captcha/get", web.PermitAllTenantIgnore, h.get, web.JSONBody[captchaRequest](), web.JSONResponse[ResponseModel]())
	routes.Handle(http.MethodPost, "/system/captcha/check", web.PermitAllTenantIgnore, h.check, web.JSONBody[captchaRequest](), web.JSONResponse[ResponseModel]())
}

// get 获得验证码。一次部署只启用一种类型（aj.captcha.type），请求里的 captchaType 不参与分发。
// Java：CaptchaController#get。
func (h *Handler) get(c *gin.Context) {
	var req captchaRequest
	if err := web.BindJSON(c, &req); err != nil {
		web.Fail(c, err)
		return
	}
	generated, rep, err := h.engine.Get(c.Request.Context())
	if err != nil {
		web.Fail(c, err)
		return
	}
	if rep != nil {
		web.WriteJSON(c, failure(rep))
		return
	}
	web.WriteJSON(c, successData(&CaptchaVO{
		SecretKey:           &generated.SecretKey,
		OriginalImageBase64: &generated.OriginalImageBase64,
		JigsawImageBase64:   generated.JigsawImageBase64,
		WordList:            generated.WordList,
		Token:               &generated.Token,
	}))
}

// check 校验验证码。成功时回显请求并置 result=true，清空 browserInfo 与 clientUid（resetClientFlag）。
// 单一类型模式没有前置的 token 判空：token 为 null 时按 `RUNNING:CAPTCHA:null` 查不到处理。
// Java：CaptchaController#check。
func (h *Handler) check(c *gin.Context) {
	var req captchaRequest
	if err := web.BindJSON(c, &req); err != nil {
		web.Fail(c, err)
		return
	}
	token := "null"
	if req.Token != nil {
		token = *req.Token
	}
	rep, err := h.engine.Check(c.Request.Context(), token, req.PointJSON)
	if err != nil {
		web.Fail(c, err)
		return
	}
	if rep != nil {
		web.WriteJSON(c, failure(rep))
		return
	}
	echo := &CaptchaVO{
		CaptchaID: req.CaptchaID, ProjectCode: req.ProjectCode, CaptchaType: req.CaptchaType,
		CaptchaOriginalPath: req.CaptchaOriginalPath, CaptchaFontType: req.CaptchaFontType,
		CaptchaFontSize: req.CaptchaFontSize, SecretKey: req.SecretKey, OriginalImageBase64: req.OriginalImageBase64,
		JigsawImageBase64: req.JigsawImageBase64, PointJSON: req.PointJSON, Token: req.Token, Result: true,
		CaptchaVerification: req.CaptchaVerification,
	}
	if req.Ts != nil {
		ts := web.Long(*req.Ts)
		echo.Ts = &ts
	}
	web.WriteJSON(c, successData(echo))
}
