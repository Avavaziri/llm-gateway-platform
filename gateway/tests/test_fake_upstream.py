from fastapi.testclient import TestClient

from llm_gateway.fake_upstream import create_fake


def test_fake_speaks_both_protocols_and_injects_faults():
    c = TestClient(create_fake("primary", required_key="k"))
    msg = {"model": "m", "max_tokens": 5, "messages": [{"role": "user", "content": "hello"}]}
    assert c.post("/v1/messages", json=msg).status_code == 401
    ok = c.post("/v1/messages", json=msg, headers={"x-api-key": "k"}).json()
    assert ok["content"][0]["text"] == "[primary] reply to: hello"
    oa = c.post("/v1/chat/completions", json=msg, headers={"Authorization": "Bearer k"}).json()
    assert oa["choices"][0]["message"]["content"].startswith("[primary]")

    c.post("/_fault", json={"mode": "rate_limit", "retry_after": 9})
    r = c.post("/v1/messages", json=msg, headers={"x-api-key": "k"})
    assert r.status_code == 429 and r.headers["retry-after"] == "9"
    c.post("/_fault", json={"mode": "error", "status": 529})
    assert c.post("/v1/messages", json=msg, headers={"x-api-key": "k"}).status_code == 529
    c.post("/_fault", json={"mode": "quota"})
    q = c.post("/v1/chat/completions", json=msg, headers={"Authorization": "Bearer k"})
    assert q.json()["error"]["code"] == "insufficient_quota"
    q = c.post("/v1/messages", json=msg, headers={"x-api-key": "k"})
    assert q.status_code == 400 and "credit balance" in q.json()["error"]["message"]
    counts = {"200": 2, "400": 1, "401": 1, "429": 2, "529": 1}
    assert c.get("/_stats").json()["by_status"] == counts
    c.post("/_reset")
    assert c.get("/_stats").json()["requests"] == 0
