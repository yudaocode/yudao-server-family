package file

import (
	"context"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"testing"
	"time"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/infra/enums"
)

// failingReader 先给出一部分内容，再返回读取错误（模拟上传中断）。
type failingReader struct {
	head []byte
	done bool
}

var errInjected = errors.New("注入的读取错误")

func (r *failingReader) Read(p []byte) (int, error) {
	if !r.done {
		r.done = true
		return copy(p, r.head), nil
	}
	return 0, errInjected
}

func newLocal(t *testing.T) (localClient, string) {
	t.Helper()
	base := filepath.Join(t.TempDir(), "store")
	return localClient{configID: 7, basePath: base, domain: "http://h"}, base
}

func readLocal(t *testing.T, client localClient, path string) (string, bool) {
	t.Helper()
	content, err := client.open(context.Background(), path)
	if err != nil {
		t.Fatalf("open %s: %v", path, err)
	}
	if content == nil {
		return "", false
	}
	defer content.Close()
	data, err := io.ReadAll(content)
	if err != nil {
		t.Fatal(err)
	}
	return string(data), true
}

// entries 列出目录下的所有文件名（相对 base，含隐藏文件），用于确认没有残留的临时文件。
func entries(t *testing.T, base string) []string {
	t.Helper()
	var names []string
	err := filepath.WalkDir(base, func(path string, d os.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if !d.IsDir() {
			rel, _ := filepath.Rel(base, path)
			names = append(names, filepath.ToSlash(rel))
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	return names
}

func TestLocalUploadOpenDelete(t *testing.T) {
	ctx := context.Background()
	client, base := newLocal(t)
	// basePath 不存在时读与删按不存在处理，上传时创建
	if _, ok := readLocal(t, client, "a/b.txt"); ok {
		t.Fatal("basePath 不存在时应读不到")
	}
	if err := client.delete(ctx, "a/b.txt"); err != nil {
		t.Fatal(err)
	}
	url, err := client.upload(ctx, strings.NewReader("one"), "a/b.txt", "", nil)
	if err != nil || url != "http://h/admin-api/infra/file/7/get/a/b.txt" {
		t.Fatalf("upload: %q %v", url, err)
	}
	if _, err := client.upload(ctx, strings.NewReader("two"), "a/b.txt", "", nil); err != nil {
		t.Fatal(err)
	}
	if got, ok := readLocal(t, client, "a/b.txt"); !ok || got != "two" {
		t.Fatalf("覆盖后读到 %q %v", got, ok)
	}
	if names := entries(t, base); len(names) != 1 || names[0] != "a/b.txt" {
		t.Fatalf("目录里应只有目标文件: %v", names)
	}
	// 目录、不存在、某一级是普通文件：都按不存在
	for _, path := range []string{"a", "a/none.txt", "a/b.txt/c.txt", "x/y.txt"} {
		if _, ok := readLocal(t, client, path); ok {
			t.Errorf("%s 应读不到", path)
		}
	}
	// 删除目录递归删除
	if err := client.delete(ctx, "a"); err != nil {
		t.Fatal(err)
	}
	if names := entries(t, base); len(names) != 0 {
		t.Fatalf("删除后仍有 %v", names)
	}
	for _, path := range []string{"", "../a.txt", "/a.txt", "a//b.txt", "./a.txt"} {
		var service *exception.ServiceError
		if _, err := client.upload(ctx, strings.NewReader("x"), path, "", nil); !errors.As(err, &service) ||
			service.Code != enums.FilePathInvalid.Code {
			t.Errorf("upload %q: %v", path, err)
		}
		if _, err := client.open(ctx, path); !errors.As(err, &service) {
			t.Errorf("open %q: %v", path, err)
		}
	}
}

// TestLocalUploadLongName 文件名写满文件系统的单级上限（255 字节）时照常上传、覆盖、读取：临时名长度固定，不因
// 目标名过长而建不出来。
func TestLocalUploadLongName(t *testing.T) {
	ctx := context.Background()
	client, base := newLocal(t)
	for _, name := range []string{strings.Repeat("a", 251) + ".txt", strings.Repeat("中", 83) + "ab.txt"} {
		if len(name) != 255 {
			t.Fatalf("样本长度 %d", len(name))
		}
		path := "long/" + name
		for _, content := range []string{"one", "two"} {
			if _, err := client.upload(ctx, strings.NewReader(content), path, "", nil); err != nil {
				t.Fatalf("upload %d 字节的文件名: %v", len(name), err)
			}
			if got, ok := readLocal(t, client, path); !ok || got != content {
				t.Fatalf("读到 %q %v", got, ok)
			}
		}
		if names := entries(t, base); len(names) != 1 || names[0] != path {
			t.Fatalf("目录里应只有目标文件: %v", names)
		}
		if err := client.delete(ctx, "long"); err != nil {
			t.Fatal(err)
		}
	}
}

// TestLocalUploadFailureKeepsOldContent 写入中断或改名失败：返回错误，原有内容不变，不留临时文件。
func TestLocalUploadFailureKeepsOldContent(t *testing.T) {
	ctx := context.Background()
	client, base := newLocal(t)
	if _, err := client.upload(ctx, strings.NewReader("old"), "d/a.txt", "", nil); err != nil {
		t.Fatal(err)
	}
	if _, err := client.upload(ctx, &failingReader{head: []byte("new partial")}, "d/a.txt", "", nil); !errors.Is(err, errInjected) {
		t.Fatalf("写入中断应返回读取错误: %v", err)
	}
	if got, _ := readLocal(t, client, "d/a.txt"); got != "old" {
		t.Fatalf("中断后内容为 %q", got)
	}
	// 目标是非空目录：改名失败
	if err := os.MkdirAll(filepath.Join(base, "d", "dir", "x"), 0o755); err != nil {
		t.Fatal(err)
	}
	if _, err := client.upload(ctx, strings.NewReader("x"), "d/dir", "", nil); err == nil {
		t.Fatal("目标是非空目录时应失败")
	}
	if names := entries(t, base); strings.Join(names, ",") != "d/a.txt" {
		t.Fatalf("留下了临时文件: %v", names)
	}
}

// TestLocalOpenErrors 没有权限等错误照常返回（不当作不存在）；命名管道不是普通文件，打开时不阻塞。
func TestLocalOpenErrors(t *testing.T) {
	ctx := context.Background()
	client, base := newLocal(t)
	if _, err := client.upload(ctx, strings.NewReader("x"), "locked/a.txt", "", nil); err != nil {
		t.Fatal(err)
	}
	if err := syscall.Mkfifo(filepath.Join(base, "pipe"), 0o644); err != nil {
		t.Fatal(err)
	}
	done := make(chan bool, 1)
	go func() {
		_, ok := readLocal(t, client, "pipe")
		done <- ok
	}()
	select {
	case ok := <-done:
		if ok {
			t.Fatal("命名管道应按不是普通文件返回 nil")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("打开命名管道阻塞")
	}
	if os.Geteuid() == 0 {
		t.Skip("root 不受目录权限限制")
	}
	locked := filepath.Join(base, "locked")
	if err := os.Chmod(locked, 0); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.Chmod(locked, 0o755) })
	content, err := client.open(ctx, "locked/a.txt")
	if content != nil || !errors.Is(err, os.ErrPermission) {
		t.Fatalf("没有权限应返回错误: %v %v", content, err)
	}
}
