import json
import sqlite3
import threading
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError

from fastapi.testclient import TestClient

import server


class FakeResponse:
    def __init__(self, payload=b"{}"):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.payload


class FakeTMS:
    def __init__(self, serviceable=True):
        self.serviceable_value = serviceable
        self.writes = []
        self.serviceability_checks = []

    def serviceable(self, pincode):
        self.serviceability_checks.append(pincode)
        return {"serviceable": self.serviceable_value}

    def ndr_for_awb(self, awb):
        return event(awb=awb)

    def write(self, awb, action, payload, op_key):
        self.writes.append({"awb": awb, "action": action, "payload": payload, "op_key": op_key})
        return {"ok": True}

    def shipment(self, awb):
        return {"awb": awb, "timeline": []}


def event(reason="CUSTOMER_NOT_REACHABLE", language="en", awb="TEST-AWB", city="Mumbai"):
    return {
        "awb": awb,
        "ndr_id": f"NDR-{awb}",
        "reason_code": reason,
        "language": language,
        "brand": "Test brand",
        "address": {"city": city},
        "customer": {"preferred_language": language},
    }


def conversation_with_fake(fake, **kwargs):
    key=f"test:{kwargs.get('awb', 'TEST-AWB')}"
    server.TMS_OVERRIDES[key]=fake
    cid,_=server.create_conversation(event(**kwargs),api_key=key)
    return cid, key


def test_tms_retries_429_and_500_with_backoff(monkeypatch):
    server.LIMITER.wait=lambda key: None
    sleeps=[]
    monkeypatch.setattr(server.time, "sleep", lambda seconds: sleeps.append(seconds))
    responses=[HTTPError("https://tms.test", 429, "rate", {"Retry-After":"2"}, BytesIO()), HTTPError("https://tms.test", 500, "server", {}, BytesIO()), FakeResponse(b'{"ok":true}')]

    def urlopen(req, timeout):
        result=responses.pop(0)
        if isinstance(result, Exception): raise result
        return result

    monkeypatch.setattr(server.urllib.request, "urlopen", urlopen)
    assert server.TMSClient("key").request("GET", "/health") == {"ok": True}
    assert sleeps[0] == 2
    assert len(sleeps) == 2


def test_lost_write_reconciles_before_second_post():
    class LostResponseTMS(FakeTMS):
        def write(self, awb, action, payload, op_key):
            self.writes.append({"awb": awb, "action": action, "payload": payload, "op_key": op_key})
            raise RuntimeError("response lost after mutation")

        def shipment(self, awb):
            return {"awb": awb, "timeline": [{"action": "reattempt", "status": "scheduled"}]}

    fake=LostResponseTMS()
    cid,key=conversation_with_fake(fake, awb="LOST-AWB")
    row=server.conversation(cid)
    result=server.finish_write(row, "reattempt", {"date":"2026-12-29", "slot":"morning"}, key)
    assert result["reconciled"] is True
    assert len(fake.writes) == 1


def test_duplicate_operation_is_one_external_write():
    fake=FakeTMS()
    cid,key=conversation_with_fake(fake, awb="DUP-AWB")
    row=server.conversation(cid)
    payload={"date":"2026-12-29", "slot":"morning"}
    first=server.finish_write(row, "reattempt", payload, key)
    second=server.finish_write(row, "reattempt", payload, key)
    assert first.get("__deduped") is None
    assert second["__deduped"] is True
    assert len(fake.writes) == 1


def test_concurrent_confirmations_have_one_write_and_one_confirmation():
    class SlowTMS(FakeTMS):
        def write(self, awb, action, payload, op_key):
            import time
            time.sleep(0.02)
            return super().write(awb, action, payload, op_key)

    fake=SlowTMS()
    cid,key=conversation_with_fake(fake, awb="RACE-AWB")
    row=server.conversation(cid)
    payload={"date":"2026-12-29", "slot":"morning"}
    replies=[]
    threads=[threading.Thread(target=lambda: replies.append(server.do_action(cid,"reattempt",payload))) for _ in range(2)]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    assert len(fake.writes) == 1
    assert len([reply for reply in replies if reply]) == 1
    with server.db() as connection:
        outbound=connection.execute("SELECT COUNT(*) FROM messages WHERE conversation_id=? AND direction='outbound'", (cid,)).fetchone()[0]
    assert outbound == 2


def test_address_correction_preserves_fields_and_checks_final_pincode():
    fake=FakeTMS()
    cid,_=conversation_with_fake(fake, reason="ADDRESS_ISSUE", awb="ADDR-AWB")
    server.user_turn(cid, "Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 41102")
    pending=json.loads(server.conversation(cid)["pending_json"])
    assert pending["line1"] == "Flat 302, Shanti Apartments, Sector 21"
    assert pending["landmark"] == "SBI ATM"
    server.user_turn(cid, "Sorry, 411021 hai")
    server.user_turn(cid, "Yes")
    assert fake.serviceability_checks == ["411021", "411021"]
    assert fake.writes[0]["payload"]["pincode"] == "411021"


def test_stop_suppresses_future_messages_and_writes_opt_out():
    fake=FakeTMS()
    cid,_=conversation_with_fake(fake, awb="STOP-AWB")
    assert server.user_turn(cid, "STOP")
    assert fake.writes[0]["action"] == "opt_out"
    assert server.user_turn(cid, "Yes, tomorrow morning") == []
    assert server.conversation(cid)["opted_out"] == 1


def test_one_reminder_then_handoff():
    fake=FakeTMS()
    cid,_=conversation_with_fake(fake, awb="REMINDER-AWB")
    assert server.send_reminder(cid)
    assert server.send_reminder(cid) is None
    row=server.conversation(cid)
    assert row["status"] == "handoff"
    assert row["reminder_sent"] == 1
    with server.db() as connection:
        count=connection.execute("SELECT COUNT(*) FROM messages WHERE conversation_id=? AND direction='outbound'", (cid,)).fetchone()[0]
    assert count == 2


def test_poll_starts_in_background(monkeypatch):
    gate=threading.Event()
    def fake_poll(key):
        gate.wait(1)
        return {"status":"completed", "seen":2, "created":2}
    monkeypatch.setattr(server, "poll_once", fake_poll)
    with server.POLL_STATE_LOCK:
        server.POLL_STATE.update({"status":"idle", "seen":0, "created":0, "error":None})
    result=server.start_background_poll("test-key")
    assert result["status"] == "started"
    gate.set()


def test_exact_evaluator_contract(monkeypatch):
    fake=FakeTMS()
    server.TMS_OVERRIDES["contract-key"] = fake
    monkeypatch.setattr(server, "EVAL_ENABLED", True)
    with TestClient(server.app) as client:
        started=client.post("/api/eval/conversations", json={"awb":"CONTRACT-AWB", "tms_api_key":"contract-key"})
        assert started.status_code == 200
        body=started.json()
        assert set(body) == {"conversation_id", "messages"}
        reply=client.post(f"/api/eval/conversations/{body['conversation_id']}/messages", json={"text":"STOP"})
        assert reply.status_code == 200
        assert set(reply.json()) == {"messages"}


def test_real_fixture_replay(tmp_path, monkeypatch):
    target=server.datetime.now(server.IST).date()+timedelta(days=1)
    if target.weekday() == 6:
        target += timedelta(days=1)
    offset=(target-server.datetime.now(server.IST).date()).days
    fixtures=[
        {"conversation_id":"A","reason_code":"CUSTOMER_NOT_REACHABLE","language":"en","city":"Mumbai","brand":"X","customer_turns":[f"{target.isoformat()} morning", "Yes"],"gold":{"action":"reattempt","day_offset":offset,"slot":"morning"}},
        {"conversation_id":"B","reason_code":"ADDRESS_ISSUE","language":"en","city":"Mumbai","brand":"X","customer_turns":["Flat 1, Main Road, near SBI ATM, pincode 400021", "Yes"],"gold":{"action":"address_update","line1":"Flat 1, Main Road","landmark":"SBI ATM","pincode":"400021"}},
        {"conversation_id":"C","reason_code":"CUSTOMER_NOT_REACHABLE","language":"en","city":"Mumbai","brand":"X","customer_turns":[],"gold":{"action":"no_reply"}},
    ]
    fixture_path=tmp_path / "sample_conversations.jsonl"
    fixture_path.write_text("\n".join(json.dumps(row) for row in fixtures))
    monkeypatch.setattr(server, "FIXTURE_PATH", fixture_path)
    result=server.run_fixture_eval()
    assert result["real_engine"] is True
    assert result["correct"] == 3
    assert result["action_accuracy"] == 1.0
    assert result["field_accuracy"] == 1.0
    assert result["write_safety"] == 1.0


def test_brand_config_controls_language_and_action(monkeypatch):
    fake=FakeTMS()
    server.TMS_OVERRIDES["brand-policy-key"]=fake
    with TestClient(server.app) as client:
        saved=client.put("/api/brands/Test brand/config",json={"tone":"formal","allowed_actions":["human"],"languages":["en"]})
        assert saved.status_code==200
        ev=event(language="ta",awb="BRAND-POLICY"); ev["brand"]="Test brand"
        cid,_=server.create_conversation(ev,api_key="brand-policy-key")
        assert server.conversation(cid)["language"]=="en"
        denied=client.post(f"/api/conversations/{cid}/operator-actions",json={"action":"prepaid"})
        assert denied.status_code==403
        allowed=client.post(f"/api/conversations/{cid}/takeover",json={})
        assert allowed.status_code==200
