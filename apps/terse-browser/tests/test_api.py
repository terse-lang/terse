"""HTTP API smoke tests — namespace surface."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from terse_browser.main import app


@pytest.fixture
def client(home: Path) -> TestClient:
    # home fixture reloads main._cfg against isolated TERSE_HOME
    return TestClient(app)


@pytest.fixture
def seeded(home: Path) -> Path:
    state = home / "state.terse"
    state.write_text("# App\n## Ready\n", encoding="utf-8")
    return state


def test_health(client: TestClient, home: Path) -> None:
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "converter" in body
    assert body["where"]["home_root"] == str(home.resolve()) or Path(
        body["where"]["home_root"]
    ).resolve() == home.resolve()


def test_converter_route_when_js_present(client: TestClient) -> None:
    from terse_browser import main as m

    if m.JS_UTIL_DIR is None:
        r = client.get("/converter", follow_redirects=False)
        assert r.status_code == 503
        return
    r = client.get("/converter", follow_redirects=False)
    assert r.status_code in (307, 302)
    assert "/converter-assets/converter.html" in r.headers.get("location", "")


def test_namespace_check(client: TestClient, seeded: Path) -> None:
    r = client.post("/api/namespace/check", json={"namespace": "default"})
    assert r.status_code == 200
    body = r.json()
    assert body["namespace"] == "default"
    assert body["exists"] is True
    assert body["size_bytes"] is not None


def test_namespace_check_invalid(client: TestClient) -> None:
    r = client.post("/api/namespace/check", json={"namespace": "Not Valid"})
    assert r.status_code == 400


def test_command_both_channels(client: TestClient, seeded: Path) -> None:
    r = client.post(
        "/api/command",
        json={
            "namespace": "default",
            "declarations": "## Node(flag)\n",
            "queries": "?\n",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["op"] == "terse_command"
    assert body["returncode"] == 0
    assert "Node" in body["output"]
    assert body["namespace"] == "default"


def test_command_queries_only(client: TestClient, seeded: Path) -> None:
    r = client.post(
        "/api/command",
        json={"namespace": "default", "queries": "?\n"},
    )
    assert r.status_code == 200
    assert "Ready" in r.json()["output"]


def test_command_both_absent(client: TestClient, seeded: Path) -> None:
    r = client.post(
        "/api/command",
        json={"namespace": "default", "declarations": "", "queries": ""},
    )
    assert r.status_code == 400
    assert "channel" in r.json()["detail"].lower()


def test_info_returns_terse(client: TestClient, seeded: Path) -> None:
    r = client.post("/api/info", json={})
    assert r.status_code == 200
    body = r.json()
    out = body["output"]
    assert out.lstrip().startswith("#")
    assert "Terse Info" in out
    assert "allow_namespace_create" in out
    assert "state.terse" not in out
    assert "tool_call_count" not in out


def test_info_filtered_namespace(client: TestClient, seeded: Path) -> None:
    r = client.post("/api/info", json={"namespace": "default"})
    assert r.status_code == 200
    assert "default" in r.json()["output"]


def test_index_namespace_ui(client: TestClient) -> None:
    page = client.get("/")
    assert page.status_code == 200
    html = page.text
    assert 'id="namespace"' in html
    assert 'id="declarations"' in html
    assert 'id="queries"' in html
    assert 'id="store"' not in html
