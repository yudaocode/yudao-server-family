package sse

import (
	"log/slog"
	"sync"
	"sync/atomic"
	"time"
)

// Manager 连接登记（SseEmitterSessionManager）：按连接编号与用户键索引，同一用户同一 clientId 的新连接顶替旧连接。
type Manager struct {
	sendTimeout time.Duration
	mu          sync.RWMutex
	connections map[string]*Connection
	// users 用户键到连接（按登记顺序，CopyOnWriteArraySet）
	users    map[string][]*Connection
	shutdown atomic.Bool
}

// NewManager 创建连接登记，sendTimeout 用于关闭时发送最后一个事件。
func NewManager(sendTimeout time.Duration) *Manager {
	return &Manager{sendTimeout: sendTimeout, connections: map[string]*Connection{}, users: map[string][]*Connection{}}
}

// register 停机中或连接已关闭时返回 false；被顶替的旧连接先移出索引，再发 close REPLACED。
func (m *Manager) register(connection *Connection) bool {
	if m.shutdown.Load() {
		return false
	}
	var replaced *Connection
	m.mu.Lock()
	if connection.closed.Load() {
		m.mu.Unlock()
		return false
	}
	if connection.clientID != "" {
		for _, existing := range m.users[connection.userKey()] {
			if existing.clientID == connection.clientID {
				replaced = existing
				break
			}
		}
	}
	if replaced != nil {
		m.removeIndex(replaced)
	}
	m.connections[connection.id] = connection
	key := connection.userKey()
	m.users[key] = append(m.users[key], connection)
	m.mu.Unlock()
	if replaced != nil {
		m.close(replaced, ReasonReplaced)
	}
	if m.shutdown.Load() {
		m.remove(connection)
		return false
	}
	return true
}

func (m *Manager) remove(connection *Connection) {
	m.mu.Lock()
	m.removeIndex(connection)
	m.mu.Unlock()
}

// removeIndex 调用方持有写锁；只移除同一个连接对象（ConcurrentMap#remove(key, value)）。
func (m *Manager) removeIndex(connection *Connection) {
	if m.connections[connection.id] == connection {
		delete(m.connections, connection.id)
	}
	key := connection.userKey()
	list := m.users[key]
	for i, existing := range list {
		if existing == connection {
			list = append(list[:i:i], list[i+1:]...)
			break
		}
	}
	if len(list) == 0 {
		delete(m.users, key)
	} else {
		m.users[key] = list
	}
}

// close 首次关闭时发送 close 事件并结束响应；已关闭的只移出索引。
func (m *Manager) close(connection *Connection, reason CloseReason) {
	if !connection.markClosed() {
		m.remove(connection)
		return
	}
	connection.closeWithLastEvent(encodeClose(reason), m.sendTimeout)
	m.remove(connection)
	slog.Info("SSE 连接已关闭", "connection", connection.id, "user", connection.userKey(), "reason", reason.name)
}

// abort 不发 close 事件，直接结束响应并移出索引（发送失败、连接超时、僵尸连接）。
func (m *Manager) abort(connection *Connection) {
	if connection.markClosed() {
		connection.complete()
	}
	m.remove(connection)
}

// Shutdown 拒绝新连接，向全部连接发 close SHUTDOWN。
func (m *Manager) Shutdown() {
	m.shutdown.Store(true)
	list := m.all()
	for _, connection := range list {
		m.close(connection, ReasonShutdown)
	}
	if len(list) > 0 {
		slog.Info("已关闭 SSE 连接", "count", len(list))
	}
}

func (m *Manager) get(id string) *Connection {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return m.connections[id]
}

func (m *Manager) all() []*Connection {
	m.mu.RLock()
	defer m.mu.RUnlock()
	list := make([]*Connection, 0, len(m.connections))
	for _, connection := range m.connections {
		list = append(list, connection)
	}
	return list
}

// userConnections getConnectionList(tenantId, userType, userId)：有租户时按用户键取，否则在全部连接里按类型与用户过滤。
func (m *Manager) userConnections(tenantID *int64, userType int, userID int64) []*Connection {
	if tenantID != nil {
		m.mu.RLock()
		defer m.mu.RUnlock()
		return append([]*Connection(nil), m.users[userKey(*tenantID, userType, userID)]...)
	}
	return m.filter(nil, userType, &userID)
}

// typeConnections getConnectionList(tenantId, userType)：租户为 nil 时不按租户过滤。
func (m *Manager) typeConnections(tenantID *int64, userType int) []*Connection {
	return m.filter(tenantID, userType, nil)
}

func (m *Manager) filter(tenantID *int64, userType int, userID *int64) []*Connection {
	var result []*Connection
	for _, connection := range m.all() {
		if tenantID != nil && *tenantID != connection.tenantID {
			continue
		}
		if userType != connection.userType {
			continue
		}
		if userID != nil && *userID != connection.userID {
			continue
		}
		result = append(result, connection)
	}
	return result
}
