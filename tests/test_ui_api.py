from pathlib import Path

from fastapi.testclient import TestClient

from relaygate.ui.server import create_app


def test_ui_root_and_samples_and_state(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "ui_test.db")
    client = TestClient(app)

    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "RelayGate" in r_root.text

    r_samples = client.get("/api/samples")
    assert r_samples.status_code == 200
    samples = r_samples.json()["samples"]
    assert len(samples) >= 5

    r_state = client.get("/api/state")
    assert r_state.status_code == 200
    data = r_state.json()
    assert len(data["accounts"]) == 5
    assert len(data["incidents"]) == 4


def test_ui_ask_mock_returns_structured_trace(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "ui_ask.db")
    client = TestClient(app)

    resp = client.post(
        "/api/ask",
        json={
            "query": "Calculate and issue SLA credit for INC-2026-041",
            "account_id": "acct_acme",
            "role": "customer",
            "mock": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["mode"] == "mock"
    assert body["answer"]["action"] == "escalated"
    assert body["answer"]["credit_amount_usd"] == 920.0
    assert body["usage"]["model"] == "claude-sonnet-4-6"
    assert len(body["tool_trace"]) >= 1


def test_ui_security_headers_csrf_and_validation(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "ui_sec.db", default_mock=True)
    client = TestClient(app)

    r_root = client.get("/")
    assert r_root.headers.get("x-content-type-options") == "nosniff"
    assert r_root.headers.get("x-frame-options") == "DENY"

    # Cross-origin POST blocked
    r_csrf = client.post(
        "/api/reset-db",
        headers={"Origin": "https://evil.example", "X-RelayGate-Confirm": "reset"},
    )
    assert r_csrf.status_code == 403

    # Missing confirmation header blocked
    r_noconfirm = client.post("/api/reset-db")
    assert r_noconfirm.status_code == 400

    # Valid same-origin reset succeeds
    r_reset = client.post("/api/reset-db", headers={"X-RelayGate-Confirm": "reset"})
    assert r_reset.status_code == 200
    assert r_reset.json()["reset"] is True

    # Whitespace-only query rejected (422)
    r_ws = client.post("/api/ask", json={"query": "   ", "mock": True})
    assert r_ws.status_code == 422

    # Unsupported model override rejected (400)
    r_model = client.post(
        "/api/ask",
        json={"query": "Hello", "model": "claude-opus-unknown", "mock": True},
    )
    assert r_model.status_code == 400
