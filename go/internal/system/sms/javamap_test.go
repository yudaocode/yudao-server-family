package sms

// 期望值来自 output/go/sms-probe 下三份 Java 探针（HutoolProbe、HutoolProbe2、HutoolProbe3、HuaweiProbe，Hutool 5.8.48、
// JDK 17、时区 Asia/Shanghai）的实测输出，原样放在 probeData 里，每行「标签 TAB 输入 TAB 结果…」，非 ASCII 与反斜杠已转义。
// 运行方式见各探针源码顶部的注释。

import (
	"fmt"
	"strconv"
	"strings"
	"testing"
	"time"

	"yudao-server-family/go/internal/framework/javajson"
)

// probeData Java 探针输出，见文件头。
const probeData = `HUTOOL_JSON	{"a":1,"b":"x"}	{"a":1,"b":"x"}
HUTOOL_JSON	{"d":1.0,"e":100.0,"f":1e20,"g":1.5e-7,"h":0.1,"i":123456789012345678,"j":12345678901234567890,"k":-0.0,"l":1E3,"m":1.25E7,"n":0.001,"o":1.10,"p":123456789.5,"q":0.0}	{"d":1,"e":100,"f":1.0E20,"g":1.5E-7,"h":0.1,"i":123456789012345678,"j":12345678901234567890,"k":-0,"l":1000,"m":1.25E7,"n":0.001,"o":1.1,"p":1.234567895E8,"q":0}
HUTOOL_JSON	{"s":"a\\"b\\\\c\\/d\\u0001\\u001f\\u007f\\u0080\\u009f\\u00a0\\u00a1\\u1fff\\u2000\\u2010\\u2011\\u2027\\u2028\\u2029\\u202f\\u2030\\u2065\\u2066\\u206f\\u2070 </script> \\t\\n\\r\\b\\f \\ud83d\\ude00 \u82cb"}	{"s":"a\\"b\\\\c/d\\u0001\\u001f\u007f\\u0080\\u009f\\u00a0\u00a1\u1fff\\u2000\\u2010\u2011\u2027\\u2028\\u2029\\u202f\u2030\u2065\\u2066\\u206f\u2070 </script> \\t\\n\\r\\b\\f \U0001f600 \u82cb"}
HUTOOL_JSON	{"n":null,"o":{"p":null,"q":1},"arr":[null,1,"x",[],{}]}	{"o":{"q":1},"arr":[1,"x",[],{}]}
HUTOOL_JSON	{"a":true,"b":false}	{"a":true,"b":false}
HUTOOL_JSON	{"x":{"y":{"z":[1,2,{"w":"v"}]}}}	{"x":{"y":{"z":[1,2,{"w":"v"}]}}}
HUTOOL_JSON	{}	{}
HUTOOL_JSON	{"":1}	{"":1}
HUTOOL_JSON	{"a":9007199254740993,"b":-9007199254740993,"c":2147483648,"d":-2147483649}	{"a":9007199254740993,"b":-9007199254740993,"c":2147483648,"d":-2147483649}
HUTOOL_JSON	{"a":1e999}	EXC JSONException: JSON does not allow non-finite numbers.
HUTOOL_JSON	{"a":""}	{"a":""}
QINIU_BODY	{"code":9527,"name":"x"}	{"template_id":"tpl","parameters":{"code":9527,"name":"x"},"seq":"1"}
QINIU_BODY	{"a":null,"b":2}	{"template_id":"tpl","parameters":{"b":2},"seq":"1"}
QINIU_BODY	{"p":{"z":1,"a":null},"q":[3,null,4]}	{"template_id":"tpl","parameters":{"p":{"z":1},"q":[3,4]},"seq":"1"}
QINIU_BODY	<empty>	{"parameters":{}}
HASHMAP_ORDER	code,name	code=0,name=1,
HASHMAP_ORDER	name,code	code=1,name=0,
HASHMAP_ORDER	msgtype,text	text=1,msgtype=0,
HASHMAP_ORDER	content,text,msgtype	text=1,msgtype=2,content=0,
HASHMAP_ORDER	a,b,c,d,e,f,g,h,i,j,k,l,m,n,o,p,q,r,s,t,u,v,w,x,y,z	a=0,b=1,c=2,d=3,e=4,f=5,g=6,h=7,i=8,j=9,k=10,l=11,m=12,n=13,o=14,p=15,q=16,r=17,s=18,t=19,u=20,v=21,w=22,x=23,y=24,z=25,
HASHMAP_ORDER	Aa,BB,C#,Aa	Aa=3,BB=1,C#=2,
HASHMAP_ORDER	\u9a8c\u8bc1\u7801,\u59d3\u540d,\u65f6\u95f4,code,\U0001f600,\u82cb\u9053	\u59d3\u540d=1,\u65f6\u95f4=2,code=3,\U0001f600=4,\u82cb\u9053=5,\u9a8c\u8bc1\u7801=0,
HASHMAP_ORDER	p0,p1,p2,p3,p4,p5,p6,p7,p8,p9,p10,p11,p12,p13,p14,p15,p16,p17,p18,p19,p20,p21,p22,p23,p24,p25,p26,p27,p28,p29,p30,p31,p32,p33,p34,p35,p36,p37,p38,p39,p40	p0=0,p1=1,p2=2,p3=3,p4=4,p5=5,p6=6,p7=7,p8=8,p9=9,p30=30,p10=10,p32=32,p31=31,p12=12,p34=34,p11=11,p33=33,p14=14,p36=36,p13=13,p35=35,p16=16,p38=38,p15=15,p37=37,p18=18,p17=17,p39=39,p19=19,p40=40,p21=21,p20=20,p23=23,p22=22,p25=25,p24=24,p27=27,p26=26,p29=29,p28=28,
HASHMAP_ORDER	,a,	=2,a=1,
HASHMAP_ORDER	hello,world,hello,yudao,sms,code,mobile,name,age	world=1,code=5,sms=4,mobile=6,name=7,yudao=3,hello=2,age=8,
GETSTR	true	true
GETBOOL	true	true
GETINT	true	1
GETLONG	true	1
GETSTR	false	false
GETBOOL	false	false
GETINT	false	0
GETLONG	false	0
GETSTR	"true"	true
GETBOOL	"true"	true
GETINT	"true"	<null>
GETLONG	"true"	<null>
GETSTR	"TRUE"	TRUE
GETBOOL	"TRUE"	true
GETINT	"TRUE"	<null>
GETLONG	"TRUE"	<null>
GETSTR	"yes"	yes
GETBOOL	"yes"	true
GETINT	"yes"	<null>
GETLONG	"yes"	<null>
GETSTR	"Y"	Y
GETBOOL	"Y"	true
GETINT	"Y"	<null>
GETLONG	"Y"	<null>
GETSTR	"T"	T
GETBOOL	"T"	true
GETINT	"T"	<null>
GETLONG	"T"	<null>
GETSTR	"ok"	ok
GETBOOL	"ok"	true
GETINT	"ok"	<null>
GETLONG	"ok"	<null>
GETSTR	"1"	1
GETBOOL	"1"	true
GETINT	"1"	1
GETLONG	"1"	1
GETSTR	"on"	on
GETBOOL	"on"	true
GETINT	"on"	<null>
GETLONG	"on"	<null>
GETSTR	"\u662f"	\u662f
GETBOOL	"\u662f"	true
GETINT	"\u662f"	<null>
GETLONG	"\u662f"	<null>
GETSTR	"\u5bf9"	\u5bf9
GETBOOL	"\u5bf9"	true
GETINT	"\u5bf9"	<null>
GETLONG	"\u5bf9"	<null>
GETSTR	"\u771f"	\u771f
GETBOOL	"\u771f"	true
GETINT	"\u771f"	<null>
GETLONG	"\u771f"	<null>
GETSTR	"\u5c0d"	\u5c0d
GETBOOL	"\u5c0d"	true
GETINT	"\u5c0d"	<null>
GETLONG	"\u5c0d"	<null>
GETSTR	"\u221a"	\u221a
GETBOOL	"\u221a"	true
GETINT	"\u221a"	<null>
GETLONG	"\u221a"	<null>
GETSTR	"abc"	abc
GETBOOL	"abc"	false
GETINT	"abc"	<null>
GETLONG	"abc"	<null>
GETSTR	""	
GETBOOL	""	false
GETINT	""	<null>
GETLONG	""	<null>
GETSTR	" "	 
GETBOOL	" "	false
GETINT	" "	<null>
GETLONG	" "	<null>
GETSTR	" true "	 true 
GETBOOL	" true "	true
GETINT	" true "	<null>
GETLONG	" true "	<null>
GETSTR	1	1
GETBOOL	1	true
GETINT	1	1
GETLONG	1	1
GETSTR	0	0
GETBOOL	0	false
GETINT	0	0
GETLONG	0	0
GETSTR	2	2
GETBOOL	2	true
GETINT	2	2
GETLONG	2	2
GETSTR	0.5	0.5
GETBOOL	0.5	true
GETINT	0.5	0
GETLONG	0.5	0
GETSTR	-1	-1
GETBOOL	-1	true
GETINT	-1	-1
GETLONG	-1	-1
GETSTR	null	<null>
GETBOOL	null	<null>
GETINT	null	<null>
GETLONG	null	<null>
GETSTR	"null"	null
GETBOOL	"null"	false
GETINT	"null"	<null>
GETLONG	"null"	<null>
GETSTR	{}	{}
GETBOOL	{}	false
GETINT	{}	<null>
GETLONG	{}	<null>
GETSTR	[]	[]
GETBOOL	[]	false
GETINT	[]	<null>
GETLONG	[]	<null>
GETSTR	{"a":1}	{"a":1}
GETBOOL	{"a":1}	false
GETINT	{"a":1}	<null>
GETLONG	{"a":1}	<null>
GETSTR	[1,"x"]	[1,"x"]
GETBOOL	[1,"x"]	false
GETINT	[1,"x"]	<null>
GETLONG	[1,"x"]	<null>
GETSTR	1.0	1.0
GETBOOL	1.0	true
GETINT	1.0	1
GETLONG	1.0	1
GETSTR	100.0	100.0
GETBOOL	100.0	true
GETINT	100.0	100
GETLONG	100.0	100
GETSTR	1e2	1E+2
GETBOOL	1e2	true
GETINT	1e2	100
GETLONG	1e2	100
GETSTR	12345678901234567890	12345678901234567890
GETBOOL	12345678901234567890	false
GETINT	12345678901234567890	-350287150
GETLONG	12345678901234567890	-6101065172474983726
GETSTR	"12"	12
GETBOOL	"12"	false
GETINT	"12"	12
GETLONG	"12"	12
GETSTR	" 12 "	 12 
GETBOOL	" 12 "	false
GETINT	" 12 "	12
GETLONG	" 12 "	12
GETSTR	"12.7"	12.7
GETBOOL	"12.7"	false
GETINT	"12.7"	12
GETLONG	"12.7"	12
GETSTR	"1e2"	1e2
GETBOOL	"1e2"	false
GETINT	"1e2"	<null>
GETLONG	"1e2"	100
GETSTR	"0x10"	0x10
GETBOOL	"0x10"	false
GETINT	"0x10"	16
GETLONG	"0x10"	16
GETSTR	"12abc"	12abc
GETBOOL	"12abc"	false
GETINT	"12abc"	12
GETLONG	"12abc"	12
GETSTR	"abc12"	abc12
GETBOOL	"abc12"	false
GETINT	"abc12"	<null>
GETLONG	"abc12"	<null>
GETSTR	"1,234"	1,234
GETBOOL	"1,234"	false
GETINT	"1,234"	1234
GETLONG	"1,234"	1234
GETSTR	12.9	12.9
GETBOOL	12.9	true
GETINT	12.9	12
GETLONG	12.9	12
GETSTR	-12.9	-12.9
GETBOOL	-12.9	true
GETINT	-12.9	-12
GETLONG	-12.9	-12
GETSTR	4294967297	4294967297
GETBOOL	4294967297	true
GETINT	4294967297	1
GETLONG	4294967297	4294967297
GETSTR	"4294967297"	4294967297
GETBOOL	"4294967297"	false
GETINT	"4294967297"	1
GETLONG	"4294967297"	4294967297
GETSTR	"9223372036854775808"	9223372036854775808
GETBOOL	"9223372036854775808"	false
GETINT	"9223372036854775808"	0
GETLONG	"9223372036854775808"	-9223372036854775808
GETSTR	"+5"	+5
GETBOOL	"+5"	false
GETINT	"+5"	5
GETLONG	"+5"	5
GETSTR	"\u00a05"	\u00a05
GETBOOL	"\u00a05"	false
GETINT	"\u00a05"	5
GETLONG	"\u00a05"	5
GETSTR	"5L"	5L
GETBOOL	"5L"	false
GETINT	"5L"	5
GETLONG	"5L"	5
GETSTR	"1_000"	1_000
GETBOOL	"1_000"	false
GETINT	"1_000"	1
GETLONG	"1_000"	1
GETSTR	2147483648	2147483648
GETBOOL	2147483648	true
GETINT	2147483648	-2147483648
GETLONG	2147483648	2147483648
GETSTR	1e30	1E+30
GETBOOL	1e30	true
GETINT	1e30	1073741824
GETLONG	1e30	5076944270305263616
GETLDT	"2026-12-05 04:05:06"	2026-12-05T04:05:06
GETLDT	"2026-12-05T04:05:06"	2026-12-05T04:05:06
GETLDT	"2026-12-05T04:05:06Z"	2026-12-05T04:05:06
GETLDT	"2026-12-05T04:05:06.123Z"	2026-12-05T04:05:06.123
GETLDT	"2026-12-05T04:05:06.123456Z"	2026-12-05T04:07:09.456
GETLDT	"2026-12-05T04:05:06.123"	2026-12-05T04:05:06.123
GETLDT	"2026-12-05T04:05:06+08:00"	2026-12-05T04:05:06
GETLDT	"2026-12-05T04:05:06.123+08:00"	2026-12-05T04:05:06.123
GETLDT	"2026-12-05T04:05:06+0800"	2026-12-05T04:05:06
GETLDT	"2026-12-05 04:05:06.123"	2026-12-05T04:05:06.123
GETLDT	"2026-12-05 04:05:06.123456"	2026-12-05T04:05:06.123
GETLDT	"2026-12-05 04:05"	2026-12-05T04:05
GETLDT	"2026-12-05"	2026-12-05T00:00
GETLDT	"2026/12/05 04:05:06"	2026-12-05T04:05:06
GETLDT	"2026.12.05 04:05:06"	2026-12-05T04:05:06
GETLDT	"2026\u5e7412\u670805\u65e5 04\u65f605\u520606\u79d2"	2026-12-05T04:05:06
GETLDT	"2026-1-5 4:5:6"	2026-01-05T04:05:06
GETLDT	"20261205040506"	2026-12-05T04:05:06
GETLDT	"20261205040506123"	2026-12-05T04:05:06.123
GETLDT	"20261205"	2026-12-05T00:00
GETLDT	"1764907506000"	2025-12-05T12:05:06
GETLDT	1764907506000	2025-12-05T12:05:06
GETLDT	1764907506	1970-01-21T18:15:07.506
GETLDT	"1764907506"	null
GETLDT	"abc"	null
GETLDT	""	null
GETLDT	" "	null
GETLDT	null	null
GETLDT	true	null
GETLDT	{}	null
GETLDT	[]	null
GETLDT	"04:05:06"	2026-12-06T04:05:06
GETLDT	"2026-13-45 25:61:61"	2027-02-15T02:02:01
GETLDT	"2026-12-05 04:05:06 "	2026-12-05T04:05:06
GETLDT	"  2026-12-05 04:05:06"	2026-12-05T04:05:06
GETLDT	1.7649075E12	2025-12-05T12:05
GETLDT	"2026-12-05  04:05:06"	2026-12-05T04:05:06
GETLDT	"2026-12-05T04:05:06 +08:00"	2026-12-05T04:05:06
GETLDT	"2026-12-05T04:05"	2026-12-05T04:05
GETLDT	"2026-12-05T04:05:06.1"	2026-12-05T04:05:06.001
GETLDT	"2026-12-05T04:05:06.12Z"	2026-12-05T04:05:06.012
GETLDT	"Fri Dec 05 04:05:06 CST 2026"	2026-12-05T04:05:06
GETLDT	"2026-12-05 04:05:06Z"	null
GETLDT	"2026-12-05 04:05:06,123"	2026-12-05T04:05:06.123
GETLDT	"0000-00-00 00:00:00"	-0001-11-28T00:05:43
GETLDT	"99999-12-05 04:05:06"	null
INTEGER_VALUEOF	1234567	OK 1234567
LONG_VALUEOF	1234567	OK 1234567
INTEGER_VALUEOF		EXC java.lang.NumberFormatException: For input string: ""
LONG_VALUEOF		EXC java.lang.NumberFormatException: For input string: ""
INTEGER_VALUEOF	 	EXC java.lang.NumberFormatException: For input string: " "
LONG_VALUEOF	 	EXC java.lang.NumberFormatException: For input string: " "
INTEGER_VALUEOF	 12	EXC java.lang.NumberFormatException: For input string: " 12"
LONG_VALUEOF	 12	EXC java.lang.NumberFormatException: For input string: " 12"
INTEGER_VALUEOF	12 	EXC java.lang.NumberFormatException: For input string: "12 "
LONG_VALUEOF	12 	EXC java.lang.NumberFormatException: For input string: "12 "
INTEGER_VALUEOF	abc	EXC java.lang.NumberFormatException: For input string: "abc"
LONG_VALUEOF	abc	EXC java.lang.NumberFormatException: For input string: "abc"
INTEGER_VALUEOF	+7	OK 7
LONG_VALUEOF	+7	OK 7
INTEGER_VALUEOF	-7	OK -7
LONG_VALUEOF	-7	OK -7
INTEGER_VALUEOF	2147483648	EXC java.lang.NumberFormatException: For input string: "2147483648"
LONG_VALUEOF	2147483648	OK 2147483648
INTEGER_VALUEOF	-2147483649	EXC java.lang.NumberFormatException: For input string: "-2147483649"
LONG_VALUEOF	-2147483649	OK -2147483649
INTEGER_VALUEOF	0x10	EXC java.lang.NumberFormatException: For input string: "0x10"
LONG_VALUEOF	0x10	EXC java.lang.NumberFormatException: For input string: "0x10"
INTEGER_VALUEOF	1.5	EXC java.lang.NumberFormatException: For input string: "1.5"
LONG_VALUEOF	1.5	EXC java.lang.NumberFormatException: For input string: "1.5"
INTEGER_VALUEOF	\u0661\u0662	OK 12
LONG_VALUEOF	\u0661\u0662	OK 12
INTEGER_VALUEOF	007	OK 7
LONG_VALUEOF	007	OK 7
INTEGER_VALUEOF	+	EXC java.lang.NumberFormatException: For input string: "+"
LONG_VALUEOF	+	EXC java.lang.NumberFormatException: For input string: "+"
INTEGER_VALUEOF	-	EXC java.lang.NumberFormatException: For input string: "-"
LONG_VALUEOF	-	EXC java.lang.NumberFormatException: For input string: "-"
INTEGER_VALUEOF	99999999999999999999	EXC java.lang.NumberFormatException: For input string: "99999999999999999999"
LONG_VALUEOF	99999999999999999999	EXC java.lang.NumberFormatException: For input string: "99999999999999999999"
LONG_VALUEOF_NULL	<null>	EXC java.lang.NumberFormatException: Cannot parse null string
INTEGER_VALUEOF_NULL	<null>	EXC java.lang.NumberFormatException: Cannot parse null string
SPLIT_TRIM	a b	2
SPLIT_RAW	a b	2
SPLIT_TRIM	 a b	2
SPLIT_RAW	 a b	3
SPLIT_TRIM	a b 	2
SPLIT_RAW	a b 	2
SPLIT_TRIM	a  b	3
SPLIT_RAW	a  b	3
SPLIT_TRIM	a b c	3
SPLIT_RAW	a b c	3
SPLIT_TRIM		1
SPLIT_RAW		1
SPLIT_TRIM	 	1
SPLIT_RAW	 	0
SPLIT_TRIM	a	1
SPLIT_RAW	a	1
SPLIT_TRIM	a\u0009b	1
SPLIT_RAW	a\u0009b	1
SPLIT_TRIM	 a b 	2
SPLIT_RAW	 a b 	3
SPLIT_TRIM	a b  	2
SPLIT_RAW	a b  	2
SPLIT_TRIM	\u3000a b	2
SPLIT_RAW	\u3000a b	2
SPLIT_TRIM	\u0009a b	2
SPLIT_RAW	\u0009a b	2
TENCENT_NULL_SIGN		{"PhoneNumberSet":["1"],"TemplateId":"7"}
TENCENT_EMPTY_PARAMS		{"PhoneNumberSet":["1"],"TemplateId":"7","TemplateParamSet":[]}
DECODE	status=DELIVRD&to=%2B8615601691300&smsMsgId=abc&updateTime=2026-12-05T04%3A05%3A06Z&extend=1024&statusDesc=ok	extend=1024;statusDesc=ok;updateTime=2026-12-05T04:05:06Z;to=+8615601691300;smsMsgId=abc;status=DELIVRD;
DECODE	a=1&a=2&b=x+y&c=%E8%8A%8B&d=%zz&e=%4&f&=g&&h=1=2	=<null>;a=2;b=x+y;c=\u828b;d=%zz;e=%4;f=<null>;h=1=2;
DECODE	x=1?status=DELIVRD&extend=5	extend=5;status=DELIVRD;
DECODE	https://example.com/cb	
DECODE	https://example.com/cb?status=DELIVRD	status=DELIVRD;
DECODE	a=1&amp;b=2	a=1;b=2;
DECODE	a=1&amp;amp;b=2	a=1;amp;b=2;
DECODE	a=%F0%9F%98%80&b=%ff	a=\U0001f600;b=\ufffd;
DECODE		
DECODE	 	
DECODE	a	a=<null>;
DECODE	a=	a=;
DECODE	?a=1	a=1;
DECODE	a=1#frag	a=1#frag;
DECODE	a%3D1=2	a=1=2;
DECODEN	status=DELIVRD&to=%2B8615601691300&smsMsgId=abc&updateTime=2026-12-05T04%3A05%3A06Z&extend=1024&statusDesc=ok	6	extend	1024	statusDesc	ok	updateTime	2026-12-05T04:05:06Z	to	+8615601691300	smsMsgId	abc	status	DELIVRD
DECODEN	a=1&a=2&b=x+y&c=%E8%8A%8B&d=%zz&e=%4&f&=g&&h=1=2	8		<null>	a	2	b	x+y	c	\u828b	d	%zz	e	%4	f	<null>	h	1\u003d2
DECODEN	x=1?status=DELIVRD&extend=5	2	extend	5	status	DELIVRD
DECODEN	https://example.com/cb	0
DECODEN	https://example.com/cb?status=DELIVRD	1	status	DELIVRD
DECODEN	a=1&amp;b=2	2	a	1	b	2
DECODEN	a=1&amp;amp;b=2	2	a	1	amp\u003bb	2
DECODEN	a=%F0%9F%98%80&b=%ff	2	a	\U0001f600	b	\ufffd
DECODEN		0
DECODEN	 	0
DECODEN	a	1	a	<null>
DECODEN	a=	1	a	
DECODEN	?a=1	1	a	1
DECODEN	a=1#frag	1	a	1#frag
DECODEN	a%3D1=2	1	a\u003d1	2
DECODEN	a=1;b=2	1	a	1\u003bb\u003d2
DECODEN	a=1%26b=2	1	a	1&b\u003d2
DECODEN	 a = 1 & b = 2 	2	 b 	 2 	 a 	 1 
DECODEN	&a=1&&&b=2&	3		<null>	a	1	b	2
DECODEN	a=%E8%8A	1	a	\ufffd
DECODEN	status=DELIVRD\u000d\u000a&extend=1	2	extend	1	status	DELIVRD\u000d\u000a
DECODEN	a=1?b=2&c=3	2	b	2	c	3
DECODEN	a=1&AMP;b=2	2	a	1	AMP\u003bb	2
INSTANT	2026-12-05T04:05:06Z	OK 2026-12-05T04:05:06
INSTANT	2026-12-05T04:05:06.123Z	OK 2026-12-05T04:05:06.123
INSTANT	2026-12-05T04:05:06.123456789Z	OK 2026-12-05T04:05:06.123456789
INSTANT	2026-12-05T04:05:06.1234567891Z	EXC java.time.format.DateTimeParseException: Text '2026-12-05T04:05:06.1234567891Z' could not be parsed at index 29
INSTANT	2026-12-05T04:05:06+08:00	OK 2026-12-04T20:05:06
INSTANT	2026-12-05T04:05:06+0800	EXC java.time.format.DateTimeParseException: Text '2026-12-05T04:05:06+0800' could not be parsed at index 19
INSTANT	2026-12-05T04:05Z	EXC java.time.format.DateTimeParseException: Text '2026-12-05T04:05Z' could not be parsed at index 16
INSTANT	2026-12-05 04:05:06Z	EXC java.time.format.DateTimeParseException: Text '2026-12-05 04:05:06Z' could not be parsed at index 10
INSTANT	2026-12-05T04:05:06	EXC java.time.format.DateTimeParseException: Text '2026-12-05T04:05:06' could not be parsed at index 19
INSTANT	2026-12-05T23:59:60Z	OK 2026-12-05T23:59:59
INSTANT	2026-12-05t04:05:06z	OK 2026-12-05T04:05:06
INSTANT	 2026-12-05T04:05:06Z	EXC java.time.format.DateTimeParseException: Text ' 2026-12-05T04:05:06Z' could not be parsed at index 0
INSTANT		EXC java.time.format.DateTimeParseException: Text '' could not be parsed at index 0
INSTANT	abc	EXC java.time.format.DateTimeParseException: Text 'abc' could not be parsed at index 0
INSTANT	2026-12-05T24:00:00Z	OK 2026-12-06T00:00
INSTANT	2026-02-30T00:00:00Z	EXC java.time.format.DateTimeParseException: Text '2026-02-30T00:00:00Z' could not be parsed at index 0
INSTANT	+12026-12-05T04:05:06Z	OK +12026-12-05T04:05:06
INSTANT	-0001-12-05T04:05:06Z	OK -0001-12-05T04:05:06
INSTANT	2026-12-05T04:05:06-05:00	OK 2026-12-05T09:05:06
INSTANT	2026-12-05T04:05:06+08:00:30	OK 2026-12-04T20:04:36
INSTANT	2026-12-05T04:05:06.Z	OK 2026-12-05T04:05:06
INSTANT	2026-12-05T04:05:06,123Z	EXC java.time.format.DateTimeParseException: Text '2026-12-05T04:05:06,123Z' could not be parsed at index 19
INSTANT	20261205T040506Z	EXC java.time.format.DateTimeParseException: Text '20261205T040506Z' could not be parsed at index 0
INSTANT	<null>	EXC java.lang.NullPointerException: text
NUM	-0	-0	String	{"v":"-0"}
NUM	0	0	Integer	{"v":0}
NUM	1E5	1E+5	BigDecimal	{"v":100000}
NUM	1.5E-10	1.5E-10	BigDecimal	{"v":0.00000000015}
NUM	0.0000001	1E-7	BigDecimal	{"v":0.0000001}
NUM	0.000001	0.000001	BigDecimal	{"v":0.000001}
NUM	123456789012	123456789012	Long	{"v":123456789012}
NUM	-9223372036854775808	-9223372036854775808	Long	{"v":-9223372036854775808}
NUM	9223372036854775807	9223372036854775807	Long	{"v":9223372036854775807}
NUM	9223372036854775808	9223372036854775808	String	{"v":"9223372036854775808"}
NUM	1.7976931348623157E309	1.7976931348623157E+309	BigDecimal	{"v":1797693134862315700000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000}
NUM	-1.50e+3	-1.50E+3	BigDecimal	{"v":-1500}
NUM	1.0	1.0	BigDecimal	{"v":1}
NUM	0.10	0.10	BigDecimal	{"v":0.1}
NUM	100	100	Integer	{"v":100}
NUM	1e0	1	BigDecimal	{"v":1}
NUM	2147483647	2147483647	Integer	{"v":2147483647}
NUM	2147483648	2147483648	Long	{"v":2147483648}
NUM	-2147483648	-2147483648	Integer	{"v":-2147483648}
NUM	123456789012345678901234567890	123456789012345678901234567890	String	{"v":"123456789012345678901234567890"}
NUM	0e5	0E+5	BigDecimal	{"v":0}
NUM	0.0	0.0	BigDecimal	{"v":0}
NUM	-0.0	0.0	BigDecimal	{"v":0}
NUM	5E-1	0.5	BigDecimal	{"v":0.5}
NUM	12345678.9	12345678.9	BigDecimal	{"v":12345678.9}
NESTED	{"v":{"a":1.0,"b":null,"c":[1,null,"x\\u00a0y",{"d":1e2}],"e":"q\\"/"}}	{"a":1,"b":null,"c":[1,null,"x\\u00a0y",{"d":100}],"e":"q\\"/"}
NESTED	{"v":[]}	[]
NESTED	{"v":{}}	{}
NESTED	{"v":[null]}	[null]
NESTED	{"v":{"a":12345678901234567890}}	{"a":"12345678901234567890"}
DUP		{"a":3,"b":2}
ODD_OBJ	{"a":1} trailing	{"a":1}
ODD_OBJ	[]	EXC JSONException: A JSONObject text must begin with '{' at 1 [character 2 line 1]
ODD_OBJ	"x"	EXC JSONException: A JSONObject text must begin with '{' at 1 [character 2 line 1]
ODD_OBJ	123	EXC JSONException: A JSONObject text must begin with '{' at 1 [character 2 line 1]
ODD_OBJ		EXC JSONException: A JSONObject text must begin with '{' at 1 [character 2 line 1]
ODD_OBJ	 	EXC JSONException: A JSONObject text must begin with '{' at 1 [character 2 line 1]
ODD_OBJ	null	EXC JSONException: A JSONObject text must begin with '{' at 1 [character 2 line 1]
ODD_OBJ	{"a":1	EXC JSONException: Expected a ',' or '}' at 7 [character 8 line 1]
ODD_OBJ	{'a':'b'}	{"a":"b"}
ODD_OBJ	{a:1}	{"a":1}
ODD_OBJ	{"a":1,}	{"a":1}
ODD_OBJ	<a>1</a>	{"a":1}
ODD_OBJ	<html></html>	{"html":""}
ODD_OBJ	{"a":NaN}	{"a":"NaN"}
ODD_OBJ	{"a":01}	{"a":"01"}
ODD_ARR	[{"a":1}]	[{"a":1}] JSONObject,
ODD_ARR	{}	EXC JSONException: A JSONArray text must start with '[' at 1 [character 2 line 1]
ODD_ARR		EXC JSONException: A JSONArray text must start with '[' at 1 [character 2 line 1]
ODD_ARR	x	EXC JSONException: A JSONArray text must start with '[' at 1 [character 2 line 1]
ODD_ARR	[1,null,{"a":1}]	[1,{"a":1}] Integer,JSONObject,
ODD_ARR	[{"a":1}] x	[{"a":1}] JSONObject,
ODD_ARR	[{"a":1},]	[{"a":1}] JSONObject,
ODD_ARR	[]	[] 
ODD_ARR	null	EXC JSONException: A JSONArray text must start with '[' at 1 [character 2 line 1]
ODD_ARR	[[1]]	[[1]] JSONArray,
GETJSONARRAY	{"items":[{"a":1}]}	[{"a":1}]
GETJSONARRAY	{"items":null}	null
GETJSONARRAY	{}	null
GETJSONARRAY	{"items":"[{\\"a\\":1}]"}	[{"a":1}]
GETJSONARRAY	{"items":"abc"}	EXC JSONException: A JSONArray text must start with '[' at 1 [character 2 line 1]
GETJSONARRAY	{"items":5}	EXC JSONException: JSONArray initial value should be a string or collection or array.
GETJSONARRAY	{"items":{"a":1}}	EXC ClassCastException: class cn.hutool.json.JSONObject cannot be cast to class cn.hutool.json.JSONArray (cn.hutool.json.JSONObject and cn.hutool.json.JSONArray are in unnamed module of loader 'app')
GETJSONARRAY	{"items":true}	EXC JSONException: JSONArray initial value should be a string or collection or array.
GETJSONOBJECT	{"v":{"a":1}}	{"a":1}
GETJSONOBJECT	{"v":"{\\"a\\":1}"}	{"a":1}
GETJSONOBJECT	{"v":"abc"}	EXC JSONException: A JSONObject text must begin with '{' at 1 [character 2 line 1]
GETJSONOBJECT	{"v":5}	{}
GETJSONOBJECT	{"v":true}	{}
GETJSONOBJECT	{"v":[1]}	EXC ClassCastException: class cn.hutool.json.JSONArray cannot be cast to class cn.hutool.json.JSONObject (cn.hutool.json.JSONArray and cn.hutool.json.JSONObject are in unnamed module of loader 'app')
GETJSONOBJECT	{"v":null}	null
GETJSONOBJECT	{}	null
GETJSONOBJECT	{"v":""}	EXC JSONException: A JSONObject text must begin with '{' at 1 [character 2 line 1]
GETJSONOBJECT	{"v":1.5}	{}
ARRAY0	{"v":[]}	null
ARRAY0	{"v":[null]}	null
ARRAY0	{"v":["abc"]}	EXC JSONException: A JSONObject text must begin with '{' at 1 [character 2 line 1]
ARRAY0	{"v":["{\\"a\\":1}"]}	{"a":1}
ARRAY0	{"v":[5]}	{}
ARRAY0	{"v":[true]}	{}
ARRAY0	{"v":[[1]]}	EXC ClassCastException: class cn.hutool.json.JSONArray cannot be cast to class cn.hutool.json.JSONObject (cn.hutool.json.JSONArray and cn.hutool.json.JSONObject are in unnamed module of loader 'app')
ARRAY0	{"v":[{"a":1},{"a":2}]}	{"a":1}
ARRAY0	{"v":[null,{"a":2}]}	null
ARRAY0	{"v":[1.5]}	{}
`

type probeLine struct {
	tag    string
	fields []string // 已还原转义的输入、结果等
}

// unescapeProbe 还原探针的转义：`\\` 为反斜杠，`\uXXXX`、`\UXXXXXXXX` 为字符。
func unescapeProbe(text string) string {
	var builder strings.Builder
	for i := 0; i < len(text); i++ {
		if text[i] != '\\' || i+1 >= len(text) {
			builder.WriteByte(text[i])
			continue
		}
		switch text[i+1] {
		case '\\':
			builder.WriteByte('\\')
			i++
		case 'u', 'U':
			width := 4
			if text[i+1] == 'U' {
				width = 8
			}
			if i+2+width <= len(text) {
				if code, err := strconv.ParseUint(text[i+2:i+2+width], 16, 32); err == nil {
					builder.WriteRune(rune(code))
					i += 1 + width
					continue
				}
			}
			builder.WriteByte('\\')
		default:
			builder.WriteByte('\\')
		}
	}
	return builder.String()
}

func probeLines(tag string) []probeLine {
	var lines []probeLine
	for _, raw := range strings.Split(probeData, "\n") {
		parts := strings.Split(raw, "\t")
		if len(parts) < 2 || parts[0] != tag {
			continue
		}
		fields := make([]string, len(parts)-1)
		for i, part := range parts[1:] {
			fields[i] = unescapeProbe(part)
		}
		lines = append(lines, probeLine{tag: tag, fields: fields})
	}
	return lines
}

func mustJavaValue(t *testing.T, text string) javajson.Value {
	t.Helper()
	value, err := javajson.Parse([]byte(text), 0)
	if err != nil {
		t.Fatalf("解析 %s：%v", text, err)
	}
	return value
}

// javaLocalDateTimeString LocalDateTime#toString。
func javaLocalDateTimeString(t time.Time) string {
	year := t.Year()
	var yearText string
	switch {
	case year < 0:
		yearText = fmt.Sprintf("-%04d", -year)
	case year > 9999:
		yearText = fmt.Sprintf("+%d", year)
	default:
		yearText = fmt.Sprintf("%04d", year)
	}
	text := fmt.Sprintf("%s-%02d-%02dT%02d:%02d", yearText, int(t.Month()), t.Day(), t.Hour(), t.Minute())
	if t.Second() > 0 || t.Nanosecond() > 0 {
		text += fmt.Sprintf(":%02d", t.Second())
		switch nano := t.Nanosecond(); {
		case nano == 0:
		case nano%1_000_000 == 0:
			text += fmt.Sprintf(".%03d", nano/1_000_000)
		case nano%1000 == 0:
			text += fmt.Sprintf(".%06d", nano/1000)
		default:
			text += fmt.Sprintf(".%09d", nano)
		}
	}
	return text
}

func javaExceptionText(err error) string {
	var javaErr *JavaError
	if asJavaError(err, &javaErr) {
		return "EXC " + javaErr.Class
	}
	return "EXC " + err.Error()
}

func asJavaError(err error, target **JavaError) bool {
	javaErr, ok := err.(*JavaError)
	if ok {
		*target = javaErr
	}
	return ok
}

func nullable(value *string) string {
	if value == nil {
		return "<null>"
	}
	return *value
}

func TestHashMapOrderMatchesJava(t *testing.T) {
	lines := probeLines("HASHMAP_ORDER")
	if len(lines) < 10 {
		t.Fatalf("探针数据不足：%d", len(lines))
	}
	for _, line := range lines {
		keys := strings.Split(line.fields[0], ",")
		params := make([]KeyValue, len(keys))
		for i, key := range keys {
			params[i] = KeyValue{Key: key, Value: mustJavaValue(t, strconv.Itoa(i))}
		}
		var builder strings.Builder
		for _, entry := range hashMapEntries(params) {
			builder.WriteString(entry.Key + "=" + entry.Value.JavaString() + ",")
		}
		if builder.String() != line.fields[1] {
			t.Errorf("键 %q：得到 %q，Java 为 %q", line.fields[0], builder.String(), line.fields[1])
		}
	}
}

func TestLinkedMapEntriesKeepFirstPositionLastValue(t *testing.T) {
	params := []KeyValue{
		{Key: "a", Value: mustJavaValue(t, "1")},
		{Key: "b", Value: mustJavaValue(t, "2")},
		{Key: "a", Value: mustJavaValue(t, "3")},
	}
	var parts []string
	for _, entry := range linkedMapEntries(params) {
		parts = append(parts, entry.Key+"="+entry.Value.JavaString())
	}
	if got := strings.Join(parts, ","); got != "a=3,b=2" {
		t.Fatalf("得到 %s", got)
	}
}

func TestHutoolJSONWritesLikeJava(t *testing.T) {
	lines := probeLines("HUTOOL_JSON")
	if len(lines) != 11 {
		t.Fatalf("探针数据行数 %d", len(lines))
	}
	for _, line := range lines {
		value, err := fromJavaValue(mustJavaValue(t, line.fields[0]))
		var got string
		if err != nil {
			got = javaExceptionText(err)
			// 探针结果形如「EXC JSONException: JSON does not allow non-finite numbers.」
			if javaErr, ok := err.(*JavaError); ok {
				got = "EXC " + javaErr.Class + ": " + javaErr.Message
			}
		} else {
			var builder strings.Builder
			value.writeHutool(&builder, true)
			got = builder.String()
		}
		if got != line.fields[1] {
			t.Errorf("输入 %s：\n得到 %s\nJava %s", line.fields[0], got, line.fields[1])
		}
	}
}

// 七牛 parameters 的写出：Java 探针里键序取自 HashMap，值为 null 的键与数组里的 null 不写。
func TestQiniuParametersMatchJava(t *testing.T) {
	lines := probeLines("QINIU_BODY")
	if len(lines) != 4 {
		t.Fatalf("探针数据行数 %d", len(lines))
	}
	for _, line := range lines {
		var params []KeyValue
		if line.fields[0] != "<empty>" {
			object := mustJavaValue(t, line.fields[0])
			for i, key := range object.Keys() {
				params = append(params, KeyValue{Key: key, Value: object.Index(i)})
			}
		}
		body, err := qiniuSendBody("tpl", "", 1, params)
		if err != nil {
			t.Fatal(err)
		}
		got := extractParameters(body)
		want := extractParameters(line.fields[1])
		if got != want {
			t.Errorf("输入 %s：\n得到 %s\nJava %s", line.fields[0], got, want)
		}
	}
}

func extractParameters(body string) string {
	start := strings.Index(body, `"parameters":`)
	end := strings.LastIndex(body, `,"seq"`)
	if end < 0 {
		end = len(body) - 1
	}
	return body[start:end]
}

func parseProbeObject(t *testing.T, valueText string) jval {
	t.Helper()
	object, err := hutoolParseJSON(`{"v":`+valueText+`}`, false)
	if err != nil {
		t.Fatalf("解析 %s：%v", valueText, err)
	}
	value, _ := object.get("v")
	return value
}

func TestHutoolGettersMatchJava(t *testing.T) {
	// Hutool 的字符串转数字另有千分位逗号、指数文本等写法，这里不支持，见 stringToInteger
	unsupported := map[string]bool{`"1,234"`: true, `"1e2"`: true}
	for _, line := range probeLines("GETSTR") {
		value := parseProbeObject(t, line.fields[0])
		if got := nullable(value.str()); got != line.fields[1] {
			t.Errorf("getStr(%s) = %q，Java %q", line.fields[0], got, line.fields[1])
		}
	}
	for _, line := range probeLines("GETBOOL") {
		value := parseProbeObject(t, line.fields[0])
		got := "<null>"
		if b := value.boolean(); b != nil {
			got = strconv.FormatBool(*b)
		}
		if got != line.fields[1] {
			t.Errorf("getBool(%s) = %q，Java %q", line.fields[0], got, line.fields[1])
		}
	}
	for _, line := range probeLines("GETINT") {
		if unsupported[line.fields[0]] {
			continue
		}
		got := "<null>"
		if n := parseProbeObject(t, line.fields[0]).integer(); n != nil {
			got = strconv.Itoa(*n)
		}
		if got != line.fields[1] {
			t.Errorf("getInt(%s) = %q，Java %q", line.fields[0], got, line.fields[1])
		}
	}
	for _, line := range probeLines("GETLONG") {
		if unsupported[line.fields[0]] {
			continue
		}
		got := "<null>"
		if n := parseProbeObject(t, line.fields[0]).long(); n != nil {
			got = strconv.FormatInt(*n, 10)
		}
		if got != line.fields[1] {
			t.Errorf("getLong(%s) = %q，Java %q", line.fields[0], got, line.fields[1])
		}
	}
}

func TestHutoolLocalDateTimeMatchesJava(t *testing.T) {
	shanghai, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Skip("没有时区数据：", err)
	}
	now := time.Date(2026, 12, 5, 12, 0, 0, 0, shanghai)
	// RFC 2822 写法与公元前后的儒略历换算没有实现；HH:mm:ss 取当天，单独测
	unsupported := map[string]bool{
		`"Fri Dec 05 04:05:06 CST 2026"`: true,
		`"0000-00-00 00:00:00"`:          true,
		`"04:05:06"`:                     true,
	}
	lines := probeLines("GETLDT")
	if len(lines) < 40 {
		t.Fatalf("探针数据行数 %d", len(lines))
	}
	for _, line := range lines {
		if unsupported[line.fields[0]] {
			continue
		}
		got := "null"
		if result := parseProbeObject(t, line.fields[0]).localDateTime(shanghai, now); result != nil {
			got = javaLocalDateTimeString(*result)
		}
		if got != line.fields[1] {
			t.Errorf("getLocalDateTime(%s) = %q，Java %q", line.fields[0], got, line.fields[1])
		}
	}
	// HH:mm:ss 取当天（Java 探针当时为 2026-12-06，与运行日期有关，这里固定 now）
	today := parseProbeObject(t, `"04:05:06"`).localDateTime(shanghai, now)
	if today == nil || javaLocalDateTimeString(*today) != "2026-12-05T04:05:06" {
		t.Errorf("HH:mm:ss = %v", today)
	}
	// 毫秒时间戳落在 Location 里
	utc := parseProbeObject(t, `1764907506000`).localDateTime(time.UTC, now)
	if utc == nil || javaLocalDateTimeString(*utc) != "2025-12-05T04:05:06" {
		t.Errorf("UTC 毫秒时间戳 = %v", utc)
	}
}

func TestHutoolNumbersAndNestedValuesMatchJava(t *testing.T) {
	numbers := probeLines("NUM")
	if len(numbers) != 25 {
		t.Fatalf("数字探针行数 %d", len(numbers))
	}
	for _, line := range numbers {
		value := parseProbeObject(t, line.fields[0])
		if got := nullable(value.str()); got != line.fields[1] {
			t.Errorf("getStr(%s) = %q，Java %q", line.fields[0], got, line.fields[1])
		}
		wantKind := map[string]jkind{"Integer": jInt, "Long": jInt, "String": jString, "BigDecimal": jDecimal}[line.fields[2]]
		if value.kind != wantKind {
			t.Errorf("%s 的类型 %d，Java %s", line.fields[0], value.kind, line.fields[2])
		}
		object, _ := hutoolParseJSON(`{"v":`+line.fields[0]+`}`, false)
		var builder strings.Builder
		object.writeHutool(&builder, false)
		if builder.String() != line.fields[3] {
			t.Errorf("toString(%s) = %q，Java %q", line.fields[0], builder.String(), line.fields[3])
		}
	}
	nested := probeLines("NESTED")
	if len(nested) != 5 {
		t.Fatalf("嵌套探针行数 %d", len(nested))
	}
	for _, line := range nested {
		object, err := hutoolParseJSON(line.fields[0], false)
		if err != nil {
			t.Fatal(err)
		}
		value, _ := object.get("v")
		if got := nullable(value.str()); got != line.fields[1] {
			t.Errorf("getStr(%s) = %q，Java %q", line.fields[0], got, line.fields[1])
		}
	}
	dup := probeLines("DUP")[0]
	object, err := hutoolParseJSON(`{"a":1,"b":2,"a":3}`, false)
	if err != nil {
		t.Fatal(err)
	}
	var builder strings.Builder
	object.writeHutool(&builder, false)
	if builder.String() != dup.fields[1] {
		t.Errorf("重复键：%s，Java %s", builder.String(), dup.fields[1])
	}
}

func TestHutoolParseObjectAndArrayMatchJava(t *testing.T) {
	// Hutool 另外容忍单引号、无引号的键、尾逗号、XML 等，这里一律解析失败，不在比对范围内
	lenient := map[string]bool{`{'a':'b'}`: true, `{a:1}`: true, `{"a":1,}`: true, `<a>1</a>`: true, `<html></html>`: true,
		`{"a":NaN}`: true, `{"a":01}`: true}
	for _, line := range probeLines("ODD_OBJ") {
		if lenient[line.fields[0]] {
			continue
		}
		object, err := hutoolParseJSON(line.fields[0], false)
		if strings.HasPrefix(line.fields[1], "EXC ") {
			if err == nil {
				t.Errorf("parseObj(%q) 应失败：%s", line.fields[0], line.fields[1])
			}
			continue
		}
		if err != nil {
			t.Errorf("parseObj(%q)：%v", line.fields[0], err)
			continue
		}
		var builder strings.Builder
		object.writeHutool(&builder, false)
		if builder.String() != line.fields[1] {
			t.Errorf("parseObj(%q) = %s，Java %s", line.fields[0], builder.String(), line.fields[1])
		}
	}
	for _, line := range probeLines("ODD_ARR") {
		array, err := hutoolParseJSON(line.fields[0], true)
		if strings.HasPrefix(line.fields[1], "EXC ") {
			if err == nil {
				t.Errorf("parseArray(%q) 应失败：%s", line.fields[0], line.fields[1])
			}
			continue
		}
		if err != nil {
			if line.fields[0] == `[{"a":1},]` {
				continue // Hutool 容忍尾逗号
			}
			t.Errorf("parseArray(%q)：%v", line.fields[0], err)
			continue
		}
		var builder strings.Builder
		array.writeHutool(&builder, true)
		var classes strings.Builder
		for _, item := range array.items {
			classes.WriteString(map[jkind]string{jInt: "Integer", jObject: "JSONObject", jArray: "JSONArray"}[item.kind] + ",")
		}
		if got := builder.String() + " " + classes.String(); got != line.fields[1] {
			t.Errorf("parseArray(%q) = %q，Java %q", line.fields[0], got, line.fields[1])
		}
	}
	for _, line := range probeLines("GETJSONARRAY") {
		object, err := hutoolParseJSON(line.fields[0], false)
		if err != nil {
			t.Fatal(err)
		}
		array, err := object.arrayOf("items")
		got := "null"
		switch {
		case err != nil:
			got = javaExceptionText(err)
		case array != nil:
			var builder strings.Builder
			array.writeHutool(&builder, true)
			got = builder.String()
		}
		if want := strings.SplitN(line.fields[1], ":", 2)[0]; got != want && got != line.fields[1] {
			t.Errorf("getJSONArray(%s) = %q，Java %q", line.fields[0], got, line.fields[1])
		}
	}
	for _, line := range probeLines("GETJSONOBJECT") {
		object, err := hutoolParseJSON(line.fields[0], false)
		if err != nil {
			t.Fatal(err)
		}
		got := "null"
		result, err := object.objectOf("v")
		switch {
		case err != nil:
			got = javaExceptionText(err)
		case result != nil:
			var builder strings.Builder
			result.writeHutool(&builder, false)
			got = builder.String()
		}
		if want := strings.SplitN(line.fields[1], ":", 2)[0]; got != want && got != line.fields[1] {
			t.Errorf("getJSONObject(%s) = %q，Java %q", line.fields[0], got, line.fields[1])
		}
	}
	for _, line := range probeLines("ARRAY0") {
		object, err := hutoolParseJSON(line.fields[0], false)
		if err != nil {
			t.Fatal(err)
		}
		got := "null"
		array, err := object.arrayOf("v")
		var result *jval
		if err == nil {
			result, err = array.objectAt(0)
		}
		switch {
		case err != nil:
			got = javaExceptionText(err)
		case result != nil:
			var builder strings.Builder
			result.writeHutool(&builder, false)
			got = builder.String()
		}
		if want := strings.SplitN(line.fields[1], ":", 2)[0]; got != want && got != line.fields[1] {
			t.Errorf("getJSONArray(v).getJSONObject(0) of %s = %q，Java %q", line.fields[0], got, line.fields[1])
		}
	}
}

func TestJavaIntegerParsingMatchesJava(t *testing.T) {
	check := func(tag string, bits int) {
		lines := probeLines(tag)
		if len(lines) != 17 {
			t.Fatalf("%s 探针行数 %d", tag, len(lines))
		}
		for _, line := range lines {
			input := line.fields[0]
			value, err := javaParseInteger(&input, bits)
			got := "OK " + strconv.FormatInt(value, 10)
			if err != nil {
				javaErr := err.(*JavaError)
				got = "EXC java.lang." + javaErr.Class + ": " + javaErr.Message
			}
			if got != line.fields[1] {
				t.Errorf("%s(%q) = %q，Java %q", tag, input, got, line.fields[1])
			}
		}
	}
	check("INTEGER_VALUEOF", 32)
	check("LONG_VALUEOF", 64)
	for _, tag := range []string{"INTEGER_VALUEOF_NULL", "LONG_VALUEOF_NULL"} {
		want := probeLines(tag)[0].fields[1]
		_, err := javaParseInteger(nil, 32)
		if got := "EXC java.lang." + err.(*JavaError).Class + ": " + err.(*JavaError).Message; got != want {
			t.Errorf("%s null：%q，Java %q", tag, got, want)
		}
	}
}

func TestJavaSplitAndTrimMatchJava(t *testing.T) {
	for _, line := range probeLines("SPLIT_TRIM") {
		if got := strconv.Itoa(javaSplitSpaceLen(javaTrim(line.fields[0]))); got != line.fields[1] {
			t.Errorf("trim().split 长度 %q = %s，Java %s", line.fields[0], got, line.fields[1])
		}
	}
	for _, line := range probeLines("SPLIT_RAW") {
		if got := strconv.Itoa(javaSplitSpaceLen(line.fields[0])); got != line.fields[1] {
			t.Errorf("split 长度 %q = %s，Java %s", line.fields[0], got, line.fields[1])
		}
	}
}

func TestSubBeforeAfterLastSpace(t *testing.T) {
	cases := []struct{ in, before, after string }{
		{"id app", "id", "app"},
		{" id app", " id", "app"},
		{"id app ", "id app", ""},
		{"id  app", "id ", "app"},
		{"id", "id", ""},
		{"", "", ""},
		{" id", "", "id"},
	}
	for _, c := range cases {
		if got := subBeforeLastSpace(c.in); got != c.before {
			t.Errorf("subBefore(%q) = %q", c.in, got)
		}
		if got := subAfterLastSpace(c.in); got != c.after {
			t.Errorf("subAfter(%q) = %q", c.in, got)
		}
	}
}

func TestHutoolDecodeParamMapMatchesJava(t *testing.T) {
	// 键里带 `=` 的用例（百分号编码的等号）与按 `=` 拆分期望值冲突，单独断言
	for _, line := range probeLines("DECODE") {
		if line.fields[0] == "a%3D1=2" || line.fields[0] == "a=1&amp;amp;b=2" {
			continue
		}
		want := map[string]*string{}
		for _, pair := range strings.Split(line.fields[1], ";") {
			if pair == "" {
				continue
			}
			key, value, _ := strings.Cut(pair, "=")
			if value == "<null>" {
				want[key] = nil
			} else {
				want[key] = &value
			}
		}
		got := hutoolDecodeParamMap(line.fields[0])
		if len(got) != len(want) {
			t.Errorf("%q：得到 %d 个参数，Java %d 个（%s）", line.fields[0], len(got), len(want), line.fields[1])
			continue
		}
		for key, value := range want {
			actual, ok := got[key]
			if !ok || nullable(actual) != nullable(value) {
				t.Errorf("%q 的参数 %q = %v，Java %v", line.fields[0], key, nullable(actual), nullable(value))
			}
		}
	}
	got := hutoolDecodeParamMap("a%3D1=2")
	if v := got["a=1"]; v == nil || *v != "2" {
		t.Errorf("a%%3D1=2：%v", got)
	}
	// `&amp;` 只吃掉一层：键 "amp;b" 的值为 2
	got = hutoolDecodeParamMap("a=1&amp;amp;b=2")
	if v := got["a"]; v == nil || *v != "1" {
		t.Errorf("a=1&amp;amp;b=2：%v", got)
	}
	if v := got["amp;b"]; v == nil || *v != "2" {
		t.Errorf("a=1&amp;amp;b=2：%v", got)
	}
}

// TestHutoolDecodeParamMapStrictMatchesJava DECODEN：参数个数与逐个键值（键、值里的 ; 与 = 已转义），没有 DECODE 的歧义。
// 华为云回调的分隔符只有 `&`（以及小写的 `&amp;`），`;`、`%26`、`&AMP;` 都不分隔，空白原样保留。
func TestHutoolDecodeParamMapStrictMatchesJava(t *testing.T) {
	lines := probeLines("DECODEN")
	if len(lines) < 23 {
		t.Fatalf("探针行数 %d", len(lines))
	}
	for _, line := range lines {
		got := hutoolDecodeParamMap(line.fields[0])
		if strconv.Itoa(len(got)) != line.fields[1] {
			t.Errorf("%q：得到 %d 个参数，Java %s 个", line.fields[0], len(got), line.fields[1])
			continue
		}
		for i := 2; i+1 < len(line.fields); i += 2 {
			key, value := line.fields[i], line.fields[i+1]
			actual, ok := got[key]
			want := &value
			if value == "<null>" {
				want = nil
			}
			if !ok || nullable(actual) != nullable(want) {
				t.Errorf("%q 的参数 %q = %v，Java %v", line.fields[0], key, nullable(actual), nullable(want))
			}
		}
	}
}

func TestJavaInstantParseMatchesJava(t *testing.T) {
	lines := probeLines("INSTANT")
	if len(lines) < 20 {
		t.Fatalf("探针行数 %d", len(lines))
	}
	for _, line := range lines {
		if line.fields[0] == "<null>" {
			_, err := javaParseInstantUTC(nil)
			if err == nil || err.(*JavaError).Class != "NullPointerException" || err.(*JavaError).Message != "text" {
				t.Errorf("Instant.parse(null)：%v", err)
			}
			continue
		}
		input := line.fields[0]
		result, err := javaParseInstantUTC(&input)
		if strings.HasPrefix(line.fields[1], "EXC ") {
			if err == nil {
				t.Errorf("Instant.parse(%q) 应失败：%s", input, line.fields[1])
				continue
			}
			wantClass := strings.TrimPrefix(strings.SplitN(strings.TrimPrefix(line.fields[1], "EXC "), ":", 2)[0], "java.time.format.")
			if err.(*JavaError).Class != wantClass {
				t.Errorf("Instant.parse(%q) 异常类 %s，Java %s", input, err.(*JavaError).Class, wantClass)
			}
			continue
		}
		if err != nil {
			t.Errorf("Instant.parse(%q)：%v", input, err)
			continue
		}
		if got := "OK " + javaLocalDateTimeString(result); got != line.fields[1] {
			t.Errorf("Instant.parse(%q) = %s，Java %s", input, got, line.fields[1])
		}
	}
}

func TestHutoolQuoteEscapes(t *testing.T) {
	// 与 HutoolProbe 的 HUTOOL_JSON 用例一致：边界字符是否转义
	got := hutoolQuoteString("a/\u007f\u0080\u00a0\u00a1\u2010\u2011\u2027\u2028\u202f\u2030\u2066\u206f\u2070\x01\"\\\U0001f600")
	want := `"a/` + "\u007f" + `\u0080\u00a0` + "\u00a1" + `\u2010` + "\u2011\u2027" + `\u2028\u202f` + "\u2030" + `\u2066\u206f` + "\u2070" + `\u0001\"\\` + "\U0001f600" + `"`
	if got != want {
		t.Fatalf("得到 %s\n期望 %s", got, want)
	}
	if got := hutoolQuoteString(""); got != `""` {
		t.Fatalf("空串：%s", got)
	}
}

func TestBigDecimalText(t *testing.T) {
	cases := []struct{ in, javaString, plain string }{
		{"1.0", "1.0", "1"},
		{"1e2", "1E+2", "100"},
		{"-1.50e+3", "-1.50E+3", "-1500"},
		{"0.0000001", "1E-7", "0.0000001"},
		{"0.000001", "0.000001", "0.000001"},
		{"0e5", "0E+5", "0"},
		{"12345678.9", "12345678.9", "12345678.9"},
		{"-0.0", "0.0", "0"},
	}
	for _, c := range cases {
		d, ok := parseBigDec(c.in)
		if !ok {
			t.Fatalf("parseBigDec(%s)", c.in)
		}
		if got := d.javaString(); got != c.javaString {
			t.Errorf("%s.toString() = %s，期望 %s", c.in, got, c.javaString)
		}
		if got := d.strippedPlain(); got != c.plain {
			t.Errorf("%s 去零后的普通文本 = %s，期望 %s", c.in, got, c.plain)
		}
	}
}
