"""Tests for AI initialization, configuration, provider errors, smolagents agent and chat history."""
from __future__ import annotations

import json
import urllib.error

import pytest
from smolagents.models import ChatMessage, MessageRole, Model

from app.ai import conversation_service as conv
from app.ai import model_config as mc
from app.ai.agent_factory import AgentConfigError, build_model, format_provider_error
from app.ai.assistant import AIAssistantService


class _FakeFinalModel(Model):
    def __init__(self, reply: str = "Here is the summary."):
        super().__init__()
        self._reply = reply

    def generate(self, messages, **kwargs):
        return ChatMessage(
            role=MessageRole.ASSISTANT,
            content=None,
            tool_calls=[
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "final_answer", "arguments": json.dumps({"answer": self._reply})},
                }
            ] if False else None,
        )


class _FakeTextModel(Model):
    def __init__(self, reply: str):
        super().__init__()
        self._reply = reply

    def generate(self, messages, **kwargs):
        return ChatMessage(role=MessageRole.ASSISTANT, content=f"Thought: Done\nFinal Answer: {self._reply}")


def test_model_config_roundtrip_mask_and_reset(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("AMS_AI_API_KEY", raising=False)

    cfg = mc.AISettings(
        provider="openai_compatible",
        model_id="gpt-test",
        remote_api_base="https://api.example.com/v1",
        temperature=0.4,
        max_tokens=512,
    )
    saved_path = mc.save_ai_settings(cfg)
    assert saved_path.is_file()
    loaded = mc.load_ai_settings()
    assert loaded.provider == "openai_compatible"
    assert loaded.model_id == "gpt-test"
    assert loaded.temperature == 0.4

    mc.save_api_key("openai_compatible", "sk-TESTSECRETVALUE123456")
    assert mc.get_api_key(loaded) == "sk-TESTSECRETVALUE123456"
    assert "TESTSECRET" not in mc.mask_secret(mc.get_api_key(loaded))
    assert "sk-TESTSECRET" not in saved_path.read_text(encoding="utf-8")

    # Env var overrides stored file.
    monkeypatch.setenv("AMS_AI_API_KEY", "sk-ENVOVERRIDE999999")
    assert mc.get_api_key(loaded) == "sk-ENVOVERRIDE999999"

    reset = mc.reset_ai_settings()
    assert reset.provider == "ollama"
    assert reset.temperature == 0.2


def test_model_config_rejects_non_loopback_ollama_and_insecure_http():
    with pytest.raises(ValueError, match="loopback"):
        mc.AISettings(provider="ollama", ollama_host="http://evil.example.com:11434")
    with pytest.raises(ValueError, match="https"):
        mc.AISettings(provider="openai_compatible", remote_api_base="http://api.example.com/v1")
    # Localhost http is allowed for local OpenAI-compatible servers.
    local = mc.AISettings(provider="openai_compatible", remote_api_base="http://127.0.0.1:8000/v1")
    assert local.remote_api_base == "http://127.0.0.1:8000/v1"


def test_provider_errors_and_missing_api_key_handled_gracefully(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("AMS_AI_API_KEY", raising=False)
    with pytest.raises(AgentConfigError, match="No AI model provider"):
        build_model(mc.AISettings(provider="none"))
    with pytest.raises(AgentConfigError, match="API key is missing"):
        build_model(mc.AISettings(provider="openai_compatible", model_id="m1"))

    msg = format_provider_error(RuntimeError("Connection refused Bearer sk-abcdef1234567890"), ("sk-abcdef1234567890",))
    assert "sk-abcdef1234567890" not in msg
    assert "Ollama" in msg or "endpoint" in msg

    def _boom(*_a, **_kw):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr("urllib.request.urlopen", _boom)
    res = mc.check_model_availability(mc.AISettings(provider="ollama", model_id="qwen2.5:7b"))
    assert res["available"] is False
    assert "unavailable" in res["message"].lower()


def test_conversation_history_crud_and_usage_summary():
    cid = conv.create_conversation("Enrollment Help", module_context="Students", language="ps")
    conv.add_message(cid, "user", "How many students are active?")
    conv.add_message(cid, "assistant", "There are 10 active students.", sources=[{"title": "Doc", "url": "https://example.com"}])

    convs = conv.list_conversations(query="Enrollment")
    assert len(convs) == 1
    assert convs[0]["message_count"] == 2

    msgs = conv.get_messages(cid)
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["sources"][0]["url"] == "https://example.com"

    conv.rename_conversation(cid, "Renamed Chat")
    assert conv.list_conversations(query="Renamed")[0]["title"] == "Renamed Chat"

    stats = conv.usage_summary()
    assert stats["conversations"] == 1
    assert stats["messages"] == 2

    conv.clear_conversation(cid)
    assert conv.get_messages(cid) == []
    conv.delete_conversation(cid)
    assert conv.list_conversations() == []


def test_assistant_runs_smolagents_and_handles_missing_provider(monkeypatch):
    assistant = AIAssistantService()
    cid = conv.create_conversation("Agent Run Test")

    # Missing provider key returns graceful error message instead of crashing.
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("AMS_AI_API_KEY", raising=False)
    bad = assistant.send_message(
        cid,
        "Hello",
        settings=mc.AISettings(provider="openai_compatible", model_id="test-model"),
    )
    assert bad["status"] == "error"
    assert "API key" in bad["content"]

    # With a mock smolagents ToolCallingAgent runner, assistant persists response cleanly.
    from smolagents import ToolCallingAgent

    monkeypatch.setattr(ToolCallingAgent, "run", lambda self, task, max_steps=None: "Active students: 2")
    ok = assistant.send_message(
        cid,
        "Count students",
        settings=mc.AISettings(provider="ollama", model_id="dummy"),
        model_override=_FakeTextModel("Active students: 2"),
    )
    assert ok["status"] == "ok"
    assert "Active students: 2" in ok["content"]
    assert any(m["role"] == "assistant" for m in conv.get_messages(cid))
