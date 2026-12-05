package web

import "testing"

// TestFormDataPart 期望值来自 Tomcat 10.1.55 FileUploadBase#getFieldName、#getFileName 在 JDK 17 上实跑
// （output/go/spring-probe/DispositionProbe.java、result-disposition.log）；两处有意的差异单独注明。
func TestFormDataPart(t *testing.T) {
	cases := []struct {
		disposition, name, filename string
		isFile, ok                  bool
	}{
		{"form-data; name=\"token\"", "token", "", false, true},
		{"FORM-DATA; NAME=\"token\"", "token", "", false, true},
		{"form-dataX; name=a", "a", "", false, true},
		{"attachment; name=\"a\"", "", "", false, false},
		{"inline; name=\"a\"", "", "", false, false},
		{"form-data", "", "", false, false},
		{"form-data; name=", "", "", false, false},
		{"form-data; name=\"\"", "", "", false, false},
		{"form-data; name=\" a \"", "a", "", false, true},
		{"form-data; name = a b ", "a b", "", false, true},
		{"form-data; name=\"a;b\"", "a;b", "", false, true},
		{"form-data; name=\"a\\\"b\"", "a\\\"b", "", false, true},
		{"form-data; name=a; name=b", "b", "", false, true},
		{"form-data; name=a; filename", "a", "", true, true},
		{"form-data; name=a; filename=", "a", "", true, true},
		{"form-data; name=a; filename=\" x.txt \"", "a", "x.txt", true, true},
		{"form-data; name*=UTF-8''%E4%B8%AD%E6%96%87", "中文", "", false, true},
		{"form-data; name=\"=?UTF-8?B?5Lit5paH?=\"", "中文", "", false, true},
		{"form-data; name=\"=?UTF-8?Q?a_b=3D?=\"", "a b=", "", false, true},
		// Java 按 GBK 解码为「中文」；Go 只支持 UTF-8、ISO-8859-1、US-ASCII，保留原值
		{"form-data; name=\"=?GBK?B?1tDOxA==?=\"", "=?GBK?B?1tDOxA==?=", "", false, true},
		{"form-data; name=\"=?UTF-8?X?abc?=\"", "=?UTF-8?X?abc?=", "", false, true},
		{"form-data; name=\"x =?UTF-8?B?5Lit?= =?UTF-8?B?5paH?= y\"", "x 中文 y", "", false, true},
		{"form-data; name=a;filename=b.txt", "a", "b.txt", true, true},
		{"form-data;name=a", "a", "", false, true},
		{"form-data; Name=a; FileName=f", "a", "f", true, true},
		{"form-data; name=a\u3000", "a", "", false, true},
		{"form-data; name=\u00a0a", "\u00a0a", "", false, true},
		{"form-data; name*=UTF-8''%ZZ", "", "", false, true},
		{"form-data; name*=x-unknown''abc", "x-unknown''abc", "", false, true},
		{"form-data; name*=ISO-8859-1''%E9", "é", "", false, true},
		{"form-data; name=\"a\"; filename=\"C:\\\\dir\\\\f.txt\"", "a", "C:\\\\dir\\\\f.txt", true, true},
		{"form-data ; name=a", "a", "", false, true},
		{"form-data; name=a b; filename=\"x;y\"", "a b", "x;y", true, true},
		{"form-data; name=\"=?utf-8?Q?=E4=B8?=\"", "\ufffd", "", false, true},
		{"form-data; name=\"=?UTF-8?B?5Lit?=abc\"", "中", "", false, true},
		{"form-data; name*=UTF-8''a%2", "a", "", false, true},
		{"form-data; name=\"=?us-ascii?Q?=E9?=\"", "é", "", false, true},
		// Java：Base64 非法时抛未捕获的 IllegalArgumentException；Go 按无法解码保留原值
		{"form-data; name=\"=?utf-8?B?!!?=\"", "=?utf-8?B?!!?=", "", false, true},
		{"form-data; name=\"a", "\"a", "", false, true},
		{"form-data; name=a; filename=\"b", "a", "\"b", true, true},
		{"form-data; name=\"a\"b\"", "a\"b", "", false, true},
	}
	for _, item := range cases {
		name, filename, isFile, ok := formDataPart(item.disposition)
		if ok != item.ok || (ok && (name != item.name || isFile != item.isFile || filename != item.filename)) {
			t.Errorf("%q: 得到 (%q, %q, %v, %v)，期望 (%q, %q, %v, %v)", item.disposition, name, filename, isFile, ok,
				item.name, item.filename, item.isFile, item.ok)
		}
	}
}
