package web

import (
	_ "embed"
	"encoding/json"
	"strconv"
	"strings"
	"testing"
)

// validatorProbe testdata/ValidatorProbe.java 的输出：Hibernate Validator 8.0.3 原类与 ValidationUtils 的正则对每个输入的判断。
//
//go:embed testdata/validator_java_probe.tsv
var validatorProbe string

func TestValidatorsMatchJava(t *testing.T) {
	lines := strings.Split(strings.TrimSpace(validatorProbe), "\n")
	for _, line := range lines {
		fields := strings.Split(line, "\t")
		if len(fields) != 3 {
			t.Fatalf("样本应有三列：%q", line)
		}
		var text string
		if err := json.Unmarshal([]byte(fields[1]), &text); err != nil {
			t.Fatal(err)
		}
		if got := validatorInstance().Var(text, fields[0]) == nil; strconv.FormatBool(got) != fields[2] {
			t.Errorf("%s %s：通过=%t，Java 为 %s", fields[0], fields[1], got, fields[2])
		}
	}
}
