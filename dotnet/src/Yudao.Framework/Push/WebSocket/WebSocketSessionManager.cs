namespace Yudao.Framework.Push.WebSocket;

/// <summary>
/// 本进程的在线会话（WebSocketSessionManagerImpl）：按会话编号，以及按用户类型、用户编号索引；一个用户可以有多个会话。
/// </summary>
public sealed class WebSocketSessionManager
{
    private readonly Lock _lock = new();
    private readonly Dictionary<string, WebSocketSession> _byId = new(StringComparer.Ordinal);
    private readonly Dictionary<(int UserType, long UserId), List<WebSocketSession>> _byUser = [];

    internal void Add(WebSocketSession session)
    {
        lock (_lock)
        {
            _byId[session.Id] = session;
            var key = (session.UserType, session.UserId);
            if (!_byUser.TryGetValue(key, out var list))
            {
                _byUser[key] = list = [];
            }
            list.Add(session);
        }
    }

    /// <summary>移除会话，重复移除不报错；用户没有会话时删掉这个用户。</summary>
    internal void Remove(WebSocketSession session)
    {
        lock (_lock)
        {
            if (_byId.TryGetValue(session.Id, out var existing) && ReferenceEquals(existing, session))
            {
                _byId.Remove(session.Id);
            }
            var key = (session.UserType, session.UserId);
            if (_byUser.TryGetValue(key, out var list))
            {
                list.RemoveAll(item => ReferenceEquals(item, session));
                if (list.Count == 0)
                {
                    _byUser.Remove(key);
                }
            }
        }
    }

    internal WebSocketSession? Get(string id)
    {
        lock (_lock)
        {
            return _byId.GetValueOrDefault(id);
        }
    }

    /// <summary>指定用户的全部会话（getSessionList(userType, userId)，不按租户过滤）。</summary>
    internal List<WebSocketSession> UserSessions(int userType, long userId)
    {
        lock (_lock)
        {
            return _byUser.TryGetValue((userType, userId), out var list) ? [.. list] : [];
        }
    }

    /// <summary>指定用户类型的全部会话（getSessionList(userType)）；租户由调用方过滤。</summary>
    internal List<WebSocketSession> TypeSessions(int userType)
    {
        lock (_lock)
        {
            return _byUser.Where(pair => pair.Key.UserType == userType).SelectMany(pair => pair.Value).ToList();
        }
    }

    internal List<WebSocketSession> All()
    {
        lock (_lock)
        {
            return [.. _byId.Values];
        }
    }
}
