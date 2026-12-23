import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import init_db, reconfigure_database
from app.main import app
from app.services.tms_client import TmsClient


@pytest.fixture
def eval_client(tmp_path):
    db_file = tmp_path / "test_eval.db"
    reconfigure_database(f"sqlite:///{db_file}")
    init_db()
    settings = get_settings()
    settings.enable_eval_api = True
    settings.llm_provider = "rules"
    app.state.tms_client = TmsClient(
        base_url="https://mock-tms.local",
        rate_limit_per_min=200,
        max_retries=2,
    )
    settings.tms_base_url = "https://mock-tms.local"
    return TestClient(app)


@respx.mock
def test_eval_hook_contract_reattempt_and_dropped_response(eval_client):
    respx.get("https://mock-tms.local/v1/ndr").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "ndr_id": "NDREVAL1",
                        "awb": "DLV100",
                        "brand": "boAt",
                        "reason_code": "CUSTOMER_NOT_REACHABLE",
                        "cod_amount": 799,
                        "customer": {"name": "Asha Rao", "phone": "9876543210", "preferred_language": "en"},
                        "address": {"line1": "10 Main Rd", "city": "Bengaluru", "pincode": "560038"},
                    }
                ],
                "next_page": None,
            },
        )
    )
    seen_idem: list[str] = []

    def write_handler(request: httpx.Request) -> httpx.Response:
        seen_idem.append(request.headers["Idempotency-Key"])
        if len(seen_idem) == 1:
            raise httpx.ReadTimeout("dropped response after commit")
        return httpx.Response(200, json={"ok": True})

    respx.post("https://mock-tms.local/v1/shipments/DLV100/reattempt").mock(side_effect=write_handler)

    start = eval_client.post(
        "/api/eval/conversations",
        json={"awb": "DLV100", "tms_api_key": "tenant-secret-key"},
    )
    assert start.status_code == 200
    sdata = start.json()
    assert "conversation_id" in sdata
    assert isinstance(sdata["messages"], list) and len(sdata["messages"]) >= 1
    assert "text" in sdata["messages"][0]
    cid = sdata["conversation_id"]

    t1 = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Deliver tomorrow evening please"})
    assert t1.status_code == 200
    assert "confirm" in t1.json()["messages"][0]["text"].lower()

    t2 = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Yes, correct"})
    assert t2.status_code == 200
    assert "scheduled" in t2.json()["messages"][0]["text"].lower()
    # Verified retry used identical deterministic Idempotency-Key!
    assert len(seen_idem) == 2
    assert seen_idem[0] == seen_idem[1]


@respx.mock
def test_eval_hook_address_rejects_bad_pincode_then_updates(eval_client):
    respx.get("https://mock-tms.local/v1/ndr").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "ndr_id": "NDREVAL2",
                        "awb": "DLV200",
                        "brand": "Snitch",
                        "reason_code": "ADDRESS_ISSUE",
                        "cod_amount": 599,
                        "customer": {"name": "Rohan Verma", "phone": "9988776655", "preferred_language": "hinglish"},
                        "address": {"line1": "Old Rd", "city": "Pune", "pincode": "411001"},
                    }
                ],
                "next_page": None,
            },
        )
    )
    respx.get("https://mock-tms.local/v1/pincodes/411021").mock(
        return_value=httpx.Response(200, json={"pincode": "411021", "serviceable": True})
    )
    addr_route = respx.post("https://mock-tms.local/v1/shipments/DLV200/address").mock(
        return_value=httpx.Response(200, json={"updated": True})
    )

    cid = eval_client.post("/api/eval/conversations", json={"awb": "DLV200", "tms_api_key": "k2"}).json()["conversation_id"]
    r1 = eval_client.post(
        f"/api/eval/conversations/{cid}/messages",
        json={"text": "Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 41102"},
    )
    assert "41102" in r1.json()["messages"][0]["text"]
    assert addr_route.call_count == 0

    r2 = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Sorry, 411021 hai"})
    assert "411021" in r2.json()["messages"][0]["text"]
    assert addr_route.call_count == 0  # Awaits confirmation first!

    r3 = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Haan sahi hai"})
    assert r3.status_code == 200
    assert addr_route.call_count == 1


@respx.mock
def test_eval_hook_stop_opt_out_and_silence(eval_client):
    respx.get("https://mock-tms.local/v1/ndr").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "ndr_id": "NDREVAL3",
                        "awb": "DLV300",
                        "brand": "Plum",
                        "reason_code": "CUSTOMER_NOT_REACHABLE",
                        "cod_amount": 499,
                        "customer": {"name": "Neha", "phone": "9000011111", "preferred_language": "en"},
                        "address": {"line1": "Park St", "city": "Mumbai", "pincode": "400001"},
                    }
                ],
                "next_page": None,
            },
        )
    )
    opt_route = respx.post("https://mock-tms.local/v1/shipments/DLV300/opt-out").mock(
        return_value=httpx.Response(200, json={"opted_out": True})
    )

    cid = eval_client.post("/api/eval/conversations", json={"awb": "DLV300", "tms_api_key": "k3"}).json()["conversation_id"]
    r1 = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})
    assert len(r1.json()["messages"]) == 1
    assert opt_route.call_count == 1

    # No message ever sent after STOP
    r2 = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hi"})
    assert r2.json()["messages"] == []
