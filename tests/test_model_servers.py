"""Which model server answers Blue: LM Studio, Bionic or Basalt.

Alex, 2026-12-15: "i am running qwen 4 on basalt. can blue use that instead
of lm studio? i want to be able to decide what ai to use: bionic, lm studio,
or basalt and for blue to use the one i select or for blue to choose the one
that's running" (blue/model_servers.py, lm_model.post, the Speed panel).

Basalt as found that day: 127.0.0.1:8081, the OpenAI API under /v1 behind an
API key, /health open ({"model": "Qwen4-35B-A3B NVFP4", "loaded": true,
"max_context": 262144, "service": "basalt"}), and a 404 for a request that
names no model while several are configured. No test here reaches a real
server: requests.get/post are replaced.
"""

import json

import pytest
import requests

import bluetools as bt
from blue import lm_model, model_servers, model_settings

QWEN4 = "Qwen4-35B-A3B NVFP4"
QWEN = "qwen/qwen3.8-27b"
KEY = "test-key-not-real"


class _Response:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body if body is not None else {}

    @property
    def text(self):
        return self._body if isinstance(self._body, str) else json.dumps(self._body)

    def json(self):
        return json.loads(self.text)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)

    def close(self):
        pass


class FakeHouse:
    """LM Studio (or Bionic) on :1234 and Basalt on :8081, each up or down."""

    def __init__(self, lmstudio=None, basalt=None):
        # None = not running; else the loaded model id ("" = nothing loaded)
        self.lmstudio = lmstudio
        self.basalt = basalt
        self.posts = []
        self.gets = []

    def _port(self, url):
        return url.split("://", 1)[1].split("/", 1)[0].rsplit(":", 1)[-1]

    def get(self, url, timeout=None, headers=None, **kw):
        self.gets.append((url, dict(headers or {})))
        port = self._port(url)
        if port == "8081" and self.basalt is not None:
            if url.endswith("/health"):
                return _Response(200, {"status": "ok", "service": "basalt",
                                       "model": self.basalt or None,
                                       "loaded": bool(self.basalt),
                                       "max_context": 262144, "api_key": True})
            if url.endswith("/v1/models"):
                if (headers or {}).get("Authorization") != f"Bearer {KEY}":
                    return _Response(401, {"error": "key"})
                return _Response(200, {"data": [{"id": "Qwen3.8-Flash-Next NVFP4-DQ8"},
                                                {"id": QWEN4}]})
        if port == "1234" and self.lmstudio is not None:
            if url.endswith("/api/v0/models"):
                data = [{"id": self.lmstudio, "state": "loaded", "type": "llm",
                         "loaded_context_length": 32768}] if self.lmstudio else []
                return _Response(200, {"data": data})
            if url.endswith("/v1/models"):
                return _Response(200, {"data": []})
        raise requests.ConnectionError(f"refused: {url}")

    def post(self, url, json=None, timeout=None, headers=None, **kw):
        self.posts.append({"url": url, "json": json, "headers": dict(headers or {})})
        port = self._port(url)
        if port == "8081" and self.basalt is not None:
            if (headers or {}).get("Authorization") != f"Bearer {KEY}":
                return _Response(401, {"error": {"message": "invalid api key"}})
            if (json or {}).get("model") not in (QWEN4, "Qwen3.8-Flash-Next NVFP4-DQ8"):
                return _Response(404, {"error": {"message": "unknown model"}})
            return _Response(200, {"model": json["model"], "choices": [
                {"message": {"role": "assistant", "content": "From Basalt."}}]})
        if port == "1234" and self.lmstudio is not None:
            return _Response(200, {"model": self.lmstudio or QWEN, "choices": [
                {"message": {"role": "assistant", "content": "From LM Studio."}}]})
        raise requests.ConnectionError(f"refused: {url}")


@pytest.fixture
def house(monkeypatch, tmp_path):
    key_file = tmp_path / "basalt-api-key.txt"
    key_file.write_text(KEY + "\n", encoding="utf-8")
    monkeypatch.setenv("BLUE_BASALT_KEY_FILE", str(key_file))
    monkeypatch.setattr(model_servers, "_running_apps", lambda: {"lmstudio"})
    model_servers.forget()

    def install(**kw):
        fake = FakeHouse(**kw)
        monkeypatch.setattr(requests, "get", fake.get)
        monkeypatch.setattr(requests, "post", fake.post)
        return fake
    yield install
    model_servers.forget()


def _pick(monkeypatch, name):
    monkeypatch.setenv("BLUE_MODEL_SERVER", name)
    model_servers.forget()


URL = "http://127.0.0.1:1234/v1/chat/completions"
CHAT = {"messages": [{"role": "user", "content": "hi"}], "stream": False}


# --- the setting ----------------------------------------------------------

def test_unset_it_picks_whichever_is_running(monkeypatch):
    monkeypatch.delenv("BLUE_MODEL_SERVER", raising=False)
    assert model_settings.server() == "auto"
    monkeypatch.setenv("BLUE_MODEL_SERVER", "basalt")
    assert model_settings.server() == "basalt"


def test_a_saved_pick_wins_over_the_environment(monkeypatch):
    monkeypatch.setenv("BLUE_MODEL_SERVER", "lmstudio")
    model_settings.save(server="basalt")
    assert model_settings.server() == "basalt"
    assert model_settings.snapshot() == {"thinking": "low", "context_length": None}


@pytest.mark.parametrize("bad", ["ollama", "", None, "Basalt"])
def test_only_the_three_servers_or_auto(bad):
    with pytest.raises(ValueError):
        model_settings.save(server=bad)


# --- picking ----------------------------------------------------------------

def test_auto_prefers_a_server_with_a_model_loaded():
    found = {"lmstudio": {"up": True, "loaded": True},
             "bionic": {"up": False}, "basalt": {"up": True, "loaded": False}}
    assert model_servers.pick(found) == "lmstudio"


def test_auto_keeps_the_one_it_used_while_it_qualifies():
    both = {"lmstudio": {"up": True, "loaded": True}, "bionic": {"up": False},
            "basalt": {"up": True, "loaded": True}}
    assert model_servers.pick(both) == "basalt"
    assert model_servers.pick(both, last="lmstudio") == "lmstudio"


def test_auto_takes_bionic_with_nothing_loaded_when_it_alone_runs():
    """Bionic keeps no model loaded until asked."""
    found = {"lmstudio": {"up": False}, "bionic": {"up": True, "loaded": False},
             "basalt": {"up": False}}
    assert model_servers.pick(found) == "bionic"
    assert model_servers.pick({n: {"up": False} for n in model_servers.NAMES}) is None


def test_the_shared_address_is_called_what_is_running_there(house, monkeypatch):
    house(lmstudio="")
    monkeypatch.setattr(model_servers, "_running_apps", lambda: {"bionic"})
    found = model_servers.survey()
    assert found["bionic"]["up"] and not found["lmstudio"]["up"]
    assert not found["basalt"]["up"]


# --- sending ----------------------------------------------------------------

def test_picked_basalt_gets_the_key_and_its_loaded_model(house, monkeypatch):
    net = house(lmstudio=None, basalt=QWEN4)
    _pick(monkeypatch, "basalt")
    r = lm_model.post(URL, {**CHAT, "model": "local-model"}, timeout=5)
    assert r.json()["choices"][0]["message"]["content"] == "From Basalt."
    sent = net.posts[-1]
    assert sent["url"] == "http://127.0.0.1:8081/v1/chat/completions"
    assert sent["headers"]["Authorization"] == f"Bearer {KEY}"
    assert sent["json"]["model"] == QWEN4


def test_lazy_basalt_with_nothing_loaded_is_asked_for_a_model_it_has(house, monkeypatch):
    net = house(basalt="")
    _pick(monkeypatch, "basalt")
    lm_model.post(URL, CHAT, timeout=5)
    assert net.posts[-1]["json"]["model"] == "Qwen3.8-Flash-Next NVFP4-DQ8"


def test_lm_studio_never_sees_the_basalt_key(house, monkeypatch):
    net = house(lmstudio=QWEN, basalt=QWEN4)
    _pick(monkeypatch, "lmstudio")
    lm_model.post(URL, CHAT, timeout=5)
    assert net.posts[-1]["url"] == URL
    assert "Authorization" not in net.posts[-1]["headers"]
    assert "model" not in net.posts[-1]["json"]


def test_a_server_picked_by_hand_is_not_swapped_when_down(house, monkeypatch):
    """Alex picked Basalt: Blue says he can't reach it rather than answer
    from LM Studio."""
    house(lmstudio=QWEN, basalt=None)
    _pick(monkeypatch, "basalt")
    with pytest.raises(requests.ConnectionError):
        lm_model.post(URL, CHAT, timeout=5)
    assert "can't reach Basalt at 127.0.0.1:8081" in model_servers.unreachable_text()


def test_auto_moves_on_when_its_server_stops(house, monkeypatch):
    net = house(lmstudio=None, basalt=QWEN4)
    _pick(monkeypatch, "auto")
    lm_model.post(URL, CHAT, timeout=5)
    assert net.posts[-1]["url"].startswith("http://127.0.0.1:8081/")
    # Basalt is closed and LM Studio opened, within the minute auto keeps
    # its pick: the next message finds LM Studio at once.
    net.basalt, net.lmstudio = None, QWEN
    r = lm_model.post(URL, CHAT, timeout=5)
    assert r.json()["choices"][0]["message"]["content"] == "From LM Studio."
    assert net.posts[-1]["url"] == URL
    assert model_servers.active().name == "lmstudio"


def test_other_hosts_are_never_rerouted(house, monkeypatch):
    house(basalt=QWEN4)
    _pick(monkeypatch, "basalt")
    srv = model_servers.active()
    assert model_servers.route("http://example.org/v1/chat/completions", srv) \
        == "http://example.org/v1/chat/completions"
    assert model_servers.route(URL, srv) == "http://127.0.0.1:8081/v1/chat/completions"


def test_basalt_names_are_not_remembered_for_bionic(house, monkeypatch):
    house(basalt=QWEN4)
    lm_model.remember(QWEN)
    _pick(monkeypatch, "basalt")
    lm_model.remember(QWEN4)
    assert lm_model.fallback_model() == QWEN


def test_the_input_budget_follows_basalts_context(house, monkeypatch):
    house(basalt=QWEN4)
    _pick(monkeypatch, "basalt")
    monkeypatch.setattr(bt, "_lm_loaded_model", {"id": None})
    assert bt._detect_lm_context_size() == 262144
    assert bt._lm_loaded_model["id"] == QWEN4


def test_the_key_is_never_in_the_status(house, monkeypatch):
    house(lmstudio=None, basalt=QWEN4)
    _pick(monkeypatch, "auto")
    status = model_servers.status()
    assert KEY not in json.dumps(status)
    assert status["using"] == "basalt"
    basalt = next(s for s in status["servers"] if s["name"] == "basalt")
    assert basalt["running"] and basalt["has_key"] and basalt["model"] == QWEN4


# --- the Speed panel ----------------------------------------------------------

@pytest.fixture
def client():
    return bt.app.test_client()


def _local(**kw):
    return {"environ_base": {"REMOTE_ADDR": "127.0.0.1"}, **kw}


def test_picking_basalt_on_the_panel(client, house, monkeypatch):
    house(lmstudio=None, basalt=QWEN4)
    monkeypatch.setitem(bt._lm_budget_cache, "at", 12345.0)
    response = client.post("/model/settings", **_local(json={"server": "basalt"}))
    data = response.get_json()
    assert response.status_code == 200
    assert model_settings.server() == "basalt"
    assert data["servers"]["choice"] == "basalt"
    assert data["server"]["name"] == "basalt" and data["server"]["sets_own_context"]
    assert data["server"]["model"] == QWEN4 and data["server"]["context_length"] == 262144
    assert bt._lm_budget_cache["at"] == 0.0, "the budget is read again"


def test_a_size_picked_while_on_basalt_reloads_nothing(client, house, monkeypatch):
    net = house(basalt=QWEN4)
    model_settings.save(server="basalt")
    model_servers.forget()
    response = client.post("/model/settings", **_local(json={"context_length": 32768}))
    data = response.get_json()
    assert response.status_code == 200
    assert "Basalt sets its own context" in data["reload"]["note"]
    assert net.posts == []
    assert model_settings.context_length() == 32768   # kept for LM Studio


def test_the_panel_offers_the_servers():
    from pathlib import Path
    js = (Path(bt.__file__).parent / "blue" / "server" / "static" / "js" / "chat.js").read_text(
        encoding="utf-8")
    assert "['basalt', 'Basalt']" in js and "saveSpeed({ server: o[0] })" in js
