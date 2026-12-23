package file

import (
	"context"
	"database/sql/driver"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"testing"

	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// TestFileClientReuseMatchesJava FileClientFactoryImpl 不移除建好的客户端：经主配置用过之后，删除配置或只改 storage，
// 仍能下载、删除；没有用过的按系统异常，文件与记录都保留。配置的类型也换掉时，用过的客户端不能再用。
func TestFileClientReuseMatchesJava(t *testing.T) {
	dbConfig := `{"@class":"` + classPrefix + `db.DBFileClientConfig","domain":"http://a"}`
	for _, c := range []struct {
		name   string
		used   bool
		change func(configs map[int64][]driver.Value, base string)
		works  bool
	}{
		{"用过后删除配置", true, removeConfig, true},
		{"没用过就删除配置", false, removeConfig, false},
		{"用过后只改 storage", true, changeStorage, true},
		{"没用过就只改 storage", false, changeStorage, false},
		{"用过后配置类型也换掉", true, func(configs map[int64][]driver.Value, _ string) {
			configs[deleteLocalConfig] = []driver.Value{deleteLocalConfig, int64(enums.FileStorageDB), dbConfig}
		}, false},
		{"配置类型换掉并读过后再删除配置", true, func(configs map[int64][]driver.Value, _ string) {
			configs[0] = []driver.Value{deleteLocalConfig, int64(enums.FileStorageDB), dbConfig}
			delete(configs, deleteLocalConfig)
		}, false},
	} {
		t.Run(c.name, func(t *testing.T) {
			ctx, base := context.Background(), t.TempDir()
			writeText(t, base, "a.txt", "正文")
			writeText(t, base, "b.txt", "待删")
			row := localConfigRow(enums.FileStorageLocal, base)
			store := &deleteStore{files: []model.File{deleteRow(101, deleteLocalConfig, "b.txt")},
				configs: map[int64][]driver.Value{0: row, deleteLocalConfig: row}}
			service := store.open(t)
			if c.used {
				if _, err := service.configs.GetMasterFileClient(ctx); err != nil {
					t.Fatal(err)
				}
			}
			delete(store.configs, 0)
			c.change(store.configs, base)
			if _, ok := store.configs[0]; ok {
				if _, err := service.configs.GetMasterFileClient(ctx); err == nil {
					t.Error("配置类型与原客户端不同，应报错")
				}
			}

			text, err := readText(ctx, service, "a.txt")
			if (err == nil) != c.works || (c.works && text != "正文") {
				t.Errorf("下载 %q %v", text, err)
			}
			if err := service.DeleteFile(ctx, 101, nil); (err == nil) != c.works {
				t.Errorf("删除 %v", err)
			}
			left, events := []string{"a.txt", "b.txt"}, []string(nil)
			if c.works {
				left, events = left[:1], []string{"记录 [101] 删除人 <nil>"}
			}
			if got := entries(t, base); !reflect.DeepEqual(got, left) {
				t.Errorf("剩余文件 %q，应为 %q", got, left)
			}
			if !reflect.DeepEqual(store.events, events) {
				t.Errorf("记录的删除 %q，应为 %q", store.events, events)
			}
		})
	}
}

// TestUsedDBClientIgnoresConfigType DBFileClient 下载、删除不读配置：用过之后配置换成别的类型，或再删除配置，仍能下载、
// 删除。没有用过、存储器与配置类型不一致的建不成。
func TestUsedDBClientIgnoresConfigType(t *testing.T) {
	for _, used := range []bool{true, false} {
		ctx, storage := context.Background(), int64(enums.FileStorageLocal)
		store := &deleteStore{files: []model.File{deleteRow(101, deleteDBConfig, "x/a.txt")}, content: "正文",
			onContent: func(string) error { return nil }, configs: map[int64][]driver.Value{deleteDBConfig: {deleteDBConfig,
				int64(enums.FileStorageDB), `{"@class":"` + classPrefix + `db.DBFileClientConfig","domain":"http://a"}`}}}
		service := store.open(t)
		if used {
			if _, err := service.configs.GetFileClient(ctx, deleteDBConfig); err != nil {
				t.Fatal(err)
			}
		} else {
			storage = int64(enums.FileStorageDB)
		}
		store.configs[deleteDBConfig] = []driver.Value{deleteDBConfig, storage, localConfigRow(enums.FileStorageLocal, t.TempDir())[2]}
		for _, step := range []string{"换成别的类型", "再删除配置"} {
			content, err := service.OpenFile(ctx, deleteDBConfig, "x/a.txt")
			if (err == nil) != used {
				t.Errorf("用过=%v %s：下载 %v", used, step, err)
			}
			if err == nil {
				if data, err := io.ReadAll(content); err != nil || string(data) != "正文" {
					t.Errorf("%s：下载到 %q %v", step, data, err)
				}
				_ = content.Close()
			}
			store.events = nil
			if err := service.DeleteFile(ctx, 101, nil); (err == nil) != used {
				t.Errorf("用过=%v %s：删除 %v", used, step, err)
			}
			var want []string
			if used {
				want = []string{"内容 x/a.txt", "记录 [101] 删除人 <nil>"}
			}
			if !reflect.DeepEqual(store.events, want) {
				t.Errorf("用过=%v %s：删除顺序 %q，应为 %q", used, step, store.events, want)
			}
			delete(store.configs, deleteDBConfig)
		}
	}
}

// TestFileClientReuseRefreshes 用过的客户端仍跟随库里的配置，配置删除后沿用最近一次读到的。
func TestFileClientReuseRefreshes(t *testing.T) {
	ctx, first, second := context.Background(), t.TempDir(), t.TempDir()
	writeText(t, first, "a.txt", "旧目录")
	writeText(t, second, "a.txt", "新目录")
	store := &deleteStore{configs: map[int64][]driver.Value{}}
	service := store.open(t)
	for _, step := range []struct{ base, want string }{{first, "旧目录"}, {second, "新目录"}, {"", "新目录"}} {
		if step.base == "" {
			delete(store.configs, deleteLocalConfig)
		} else {
			store.configs[deleteLocalConfig] = localConfigRow(enums.FileStorageLocal, step.base)
		}
		if text, err := readText(ctx, service, "a.txt"); err != nil || text != step.want {
			t.Errorf("读到 %q %v，应为 %q", text, err, step.want)
		}
	}
}

func removeConfig(configs map[int64][]driver.Value, _ string) { delete(configs, deleteLocalConfig) }

func changeStorage(configs map[int64][]driver.Value, base string) {
	configs[deleteLocalConfig] = localConfigRow(enums.FileStorageDB, base)
}

func localConfigRow(storage int, base string) []driver.Value {
	return []driver.Value{deleteLocalConfig, int64(storage),
		fmt.Sprintf(`{"@class":"%slocal.LocalFileClientConfig","basePath":%q,"domain":"http://a"}`, classPrefix, base)}
}

func writeText(t *testing.T, dir, name, text string) {
	t.Helper()
	if err := os.WriteFile(filepath.Join(dir, name), []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
}

func readText(ctx context.Context, service *Service, path string) (string, error) {
	content, err := service.OpenFile(ctx, deleteLocalConfig, path)
	if err != nil {
		return "", err
	}
	if content == nil {
		return "", os.ErrNotExist
	}
	defer content.Close()
	data, err := io.ReadAll(content)
	return string(data), err
}
