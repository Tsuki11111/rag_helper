"""删除会话：只删目标会话；gRPC DeleteSession 的归属校验与清理。"""
from collections import namedtuple

import pytest

import app.agent.api.grpc_service as grpc_service
import app.clients.mongo_history_clients as history_clients
from app.agent.api.proto_gen import agent_pb2

_Meta = namedtuple("_Meta", "key value")


class _Result:
    def __init__(self, deleted_count: int):
        self.deleted_count = deleted_count


class _Collection:
    """最小集合替身：只实现 clear_history 用到的 delete_many / delete_one。"""

    def __init__(self, docs):
        self.docs = list(docs)

    def delete_many(self, query):
        session_id = query["session_id"]
        before = len(self.docs)
        self.docs = [d for d in self.docs if d.get("session_id") != session_id]
        return _Result(before - len(self.docs))

    def delete_one(self, query):
        session_id = query["session_id"]
        for index, doc in enumerate(self.docs):
            if doc.get("session_id") == session_id:
                self.docs.pop(index)
                return _Result(1)
        return _Result(0)


class _FakeTool:
    def __init__(self, messages, sessions):
        self.chat_message = _Collection(messages)
        self.chat_session = _Collection(sessions)


class _Context:
    class _Abort(Exception):
        def __init__(self, code, detail):
            super().__init__(detail)
            self.code = code

    def invocation_metadata(self):
        return [_Meta("authorization", "Bearer key"), _Meta("x-user-id", "u1")]

    def abort(self, code, detail):
        raise self._Abort(code, detail)


def test_clear_history_removes_only_target_session(monkeypatch):
    tool = _FakeTool(
        messages=[{"session_id": "s1"}, {"session_id": "s1"}, {"session_id": "s2"}],
        sessions=[{"session_id": "s1"}, {"session_id": "s2"}],
    )
    monkeypatch.setattr(history_clients, "get_history_mongo_tool", lambda: tool)

    assert history_clients.clear_history("s1") == 2
    assert [d["session_id"] for d in tool.chat_message.docs] == ["s2"]
    assert [d["session_id"] for d in tool.chat_session.docs] == ["s2"]


def _servicer(monkeypatch, *, owner_ok=True, messages=3, threads=2):
    calls = {"owner": [], "history": [], "checkpoints": []}
    monkeypatch.setattr(grpc_service, "verify_key",
                        lambda key: {"tenant_id": "t1"})

    def _ensure(session_id, user_id=None, tenant_id=None):
        calls["owner"].append((session_id, user_id))
        if not owner_ok:
            raise PermissionError("会话 s1 不属于当前用户")

    monkeypatch.setattr(grpc_service, "ensure_session_owner", _ensure)
    monkeypatch.setattr(grpc_service, "clear_history",
                        lambda sid: calls["history"].append(sid) or messages)
    monkeypatch.setattr(grpc_service, "delete_session_checkpoints",
                        lambda sid: calls["checkpoints"].append(sid) or threads)
    return grpc_service.AgentServiceServicer(), calls


def test_grpc_delete_session_cleans_messages_and_checkpoints(monkeypatch):
    servicer, calls = _servicer(monkeypatch)

    reply = servicer.DeleteSession(
        agent_pb2.DeleteSessionRequest(session_id="s1"), _Context())

    assert reply.deleted is True
    assert calls["owner"] == [("s1", "u1")]
    assert calls["history"] == ["s1"]
    assert calls["checkpoints"] == ["s1"]


def test_grpc_delete_session_rejects_other_owner(monkeypatch):
    servicer, calls = _servicer(monkeypatch, owner_ok=False)

    with pytest.raises(_Context._Abort) as exc:
        servicer.DeleteSession(
            agent_pb2.DeleteSessionRequest(session_id="s1"), _Context())

    assert exc.value.code.name == "PERMISSION_DENIED"
    assert calls["history"] == []
    assert calls["checkpoints"] == []
