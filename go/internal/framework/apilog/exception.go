package apilog

import (
	"errors"
	"fmt"
	"path/filepath"
	"reflect"
	"runtime"
	"strconv"
	"strings"
	"unicode/utf16"
)

// Exception 错误日志里异常相关的列。Go 没有 Java 的异常类与栈元素，按下面的约定填写（go/AGENTS.md 第 13 节）：
//   - exception_name：错误值的 Go 类型（如 `*errors.errorString`；panic 时是 panic 值的类型）；
//   - exception_message：`类型简称: 错误文本`（hutool ExceptionUtil#getMessage 的格式），root_cause 取
//     errors.Unwrap 链的最后一个；
//   - exception_stack_trace：`类型: 文本` 加 `\tat 函数(文件:行)` 的调用栈，按 hutool stacktraceToString 截到
//     3000 个字符（不加省略号）；
//   - class/file/method/line：调用栈里第一个业务帧（错误：调用 web.Fail、web.Respond 的函数；panic：发生 panic 的
//     函数），class 是包路径加接收者类型。
type Exception struct {
	Name             string
	Message          string
	RootCauseMessage string
	StackTrace       string
	ClassName        string
	FileName         string
	MethodName       string
	LineNumber       int
}

const stackTraceMaxLength = 3000

// skippedFramePrefixes 定位业务帧时跳过的开头几帧：运行时（panic 的辅助函数）与 web 包里转交错误的响应函数。
var skippedFramePrefixes = []string{
	"runtime.",
	"yudao-server-family/go/internal/framework/web.Respond",
	"yudao-server-family/go/internal/framework/web.FailCode",
	"yudao-server-family/go/internal/framework/web.Fail",
	"yudao-server-family/go/internal/framework/web.fail",
}

// ErrorException 按错误值与当前调用栈（skip 个调用方之上）生成异常列。
func ErrorException(err error, skip int) Exception {
	pcs := make([]uintptr, 64)
	n := runtime.Callers(skip+2, pcs)
	return build(typeName(err), err.Error(), rootCause(err), frames(pcs[:n], false))
}

// PanicException 在 recover 的 defer 里调用：调用栈从 panic 处开始。
func PanicException(recovered any) Exception {
	pcs := make([]uintptr, 64)
	n := runtime.Callers(2, pcs)
	message := fmt.Sprint(recovered)
	root := simpleName(typeName(recovered)) + ": " + message
	if err, ok := recovered.(error); ok {
		message = err.Error()
		root = rootCause(err)
	}
	return build(typeName(recovered), message, root, frames(pcs[:n], true))
}

func build(name, message, root string, stack []runtime.Frame) Exception {
	exception := Exception{
		Name:             name,
		Message:          simpleName(name) + ": " + message,
		RootCauseMessage: root,
	}
	var trace strings.Builder
	trace.WriteString(name + ": " + message)
	for _, frame := range stack {
		trace.WriteString("\n\tat " + frame.Function + "(" + filepath.Base(frame.File) + ":" + strconv.Itoa(frame.Line) + ")")
	}
	exception.StackTrace = subPre(trace.String(), stackTraceMaxLength)
	if top, ok := businessFrame(stack); ok {
		exception.ClassName, exception.MethodName = splitFunction(top.Function)
		exception.FileName = filepath.Base(top.File)
		exception.LineNumber = top.Line
	}
	return exception
}

// frames 展开调用栈；fromPanic 时去掉 runtime.gopanic 及之前（recover 所在 defer）的帧。
func frames(pcs []uintptr, fromPanic bool) []runtime.Frame {
	var result []runtime.Frame
	iterator := runtime.CallersFrames(pcs)
	for {
		frame, more := iterator.Next()
		result = append(result, frame)
		if !more {
			break
		}
	}
	if fromPanic {
		for i, frame := range result {
			if frame.Function == "runtime.gopanic" {
				return result[i+1:]
			}
		}
	}
	return result
}

func businessFrame(stack []runtime.Frame) (runtime.Frame, bool) {
	for _, frame := range stack {
		skipped := false
		for _, prefix := range skippedFramePrefixes {
			if strings.HasPrefix(frame.Function, prefix) {
				skipped = true
				break
			}
		}
		if !skipped {
			return frame, true
		}
	}
	if len(stack) > 0 {
		return stack[0], true
	}
	return runtime.Frame{}, false
}

// splitFunction `包路径.(*类型).方法` → (`包路径.类型`, `方法`)；普通函数 → (`包路径`, `函数`)。
func splitFunction(function string) (class, method string) {
	slash := strings.LastIndex(function, "/")
	dot := strings.Index(function[slash+1:], ".")
	if dot < 0 {
		return function, ""
	}
	pkg, rest := function[:slash+1+dot], function[slash+1+dot+1:]
	if strings.HasPrefix(rest, "(") {
		if end := strings.Index(rest, ")."); end > 0 {
			receiver := strings.TrimPrefix(strings.TrimPrefix(rest[:end], "("), "*")
			return pkg + "." + receiver, rest[end+2:]
		}
	}
	if receiver, name, ok := strings.Cut(rest, "."); ok && receiver != "" && !strings.HasPrefix(name, "func") {
		return pkg + "." + receiver, name
	}
	return pkg, rest
}

func typeName(value any) string {
	if value == nil {
		return "<nil>"
	}
	return reflect.TypeOf(value).String()
}

// simpleName 类型名去掉指针与包名（Class#getSimpleName）。
func simpleName(name string) string {
	name = strings.TrimLeft(name, "*")
	if dot := strings.LastIndex(name, "."); dot >= 0 {
		return name[dot+1:]
	}
	return name
}

// rootCause hutool ExceptionUtil#getRootCauseMessage：errors.Unwrap 链的最后一个。
func rootCause(err error) string {
	for {
		next := errors.Unwrap(err)
		if next == nil {
			return simpleName(typeName(err)) + ": " + err.Error()
		}
		err = next
	}
}

// subPre hutool StrUtil#subPre：取前 n 个 UTF-16 码元。
func subPre(text string, n int) string {
	units := utf16.Encode([]rune(text))
	if len(units) <= n {
		return text
	}
	return javaUTF16ToString(units[:n])
}
