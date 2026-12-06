package websocket

import "sync"

// SessionManager 本进程的在线会话（WebSocketSessionManagerImpl）：按会话编号，以及按用户类型、用户编号索引；
// 一个用户可以有多个会话。
type SessionManager struct {
	mu     sync.RWMutex
	byID   map[string]*Session
	byUser map[int]map[int64][]*Session
}

// NewSessionManager 创建会话管理。
func NewSessionManager() *SessionManager {
	return &SessionManager{byID: map[string]*Session{}, byUser: map[int]map[int64][]*Session{}}
}

func (m *SessionManager) add(session *Session) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.byID[session.id] = session
	users := m.byUser[session.user.UserType]
	if users == nil {
		users = map[int64][]*Session{}
		m.byUser[session.user.UserType] = users
	}
	users[session.user.ID] = append(users[session.user.ID], session)
}

// remove 移除会话，重复移除不报错；用户没有会话时删掉这个用户。
func (m *SessionManager) remove(session *Session) {
	m.mu.Lock()
	defer m.mu.Unlock()
	delete(m.byID, session.id)
	users := m.byUser[session.user.UserType]
	if users == nil {
		return
	}
	sessions := users[session.user.ID]
	kept := sessions[:0:0]
	for _, item := range sessions {
		if item.id != session.id {
			kept = append(kept, item)
		}
	}
	if len(kept) == 0 {
		delete(users, session.user.ID)
		return
	}
	users[session.user.ID] = kept
}

func (m *SessionManager) get(id string) *Session {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return m.byID[id]
}

// userSessions 指定用户的全部会话（getSessionList(userType, userId)，不按租户过滤）。
func (m *SessionManager) userSessions(userType int, userID int64) []*Session {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return append([]*Session(nil), m.byUser[userType][userID]...)
}

// typeSessions 指定用户类型的全部会话（getSessionList(userType)）；租户由调用方过滤。
func (m *SessionManager) typeSessions(userType int) []*Session {
	m.mu.RLock()
	defer m.mu.RUnlock()
	var result []*Session
	for _, sessions := range m.byUser[userType] {
		result = append(result, sessions...)
	}
	return result
}

// all 全部会话，停止服务时逐个关闭。
func (m *SessionManager) all() []*Session {
	m.mu.RLock()
	defer m.mu.RUnlock()
	result := make([]*Session, 0, len(m.byID))
	for _, session := range m.byID {
		result = append(result, session)
	}
	return result
}
