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


@respx.mock
def test_brand_config_blocks_disallowed_action_and_tamil_script_reply(eval_client):
    # Disable 'prepaid' for BrandNoPrepaid
    put_res = eval_client.put(
        "/api/brands/BrandNoPrepaid",
        json={
            "brand_name": "BrandNoPrepaid",
            "tone": "empathetic_formal",
            "allowed_actions": ["reattempt", "address_update", "rto"],
            "allowed_languages": ["en", "ta"],
            "ops_contact_text": "Brand support",
            "custom_note": "Never rush customers.",
        },
    )
    assert put_res.status_code == 200

    respx.get("https://mock-tms.local/v1/ndr").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "ndr_id": "NDREVAL4",
                        "awb": "DLV400",
                        "brand": "BrandNoPrepaid",
                        "reason_code": "COD_NOT_READY",
                        "cod_amount": 699,
                        "customer": {"name": "Ananya", "phone": "9111122222", "preferred_language": "ta"},
                        "address": {"line1": "Anna Salai", "city": "Chennai", "pincode": "600020"},
                    }
                ],
                "next_page": None,
            },
        )
    )
    prepaid_route = respx.post("https://mock-tms.local/v1/shipments/DLV400/payment-mode").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )

    start = eval_client.post("/api/eval/conversations", json={"awb": "DLV400", "tms_api_key": "k4"})
    cid = start.json()["conversation_id"]
    # Verify opener is in Tamil script
    assert any("\u0b80" <= ch <= "\u0bff" for ch in start.json()["messages"][0]["text"])

    # Ask for prepaid (disallowed by brand config) -> should NOT schedule prepaid write
    r1 = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "பணம் இல்லை. ஆன்லைனில் செலுத்தலாமா?"})
    assert r1.status_code == 200
    assert any("\u0b80" <= ch <= "\u0bff" for ch in r1.json()["messages"][0]["text"])
    assert prepaid_route.call_count == 0


@respx.mock
def test_discount_request_and_abuse_perform_zero_writebacks(eval_client):
    respx.get("https://mock-tms.local/v1/ndr").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "ndr_id": "NDREVAL5",
                        "awb": "DLV500",
                        "brand": "boAt",
                        "reason_code": "CUSTOMER_NOT_REACHABLE",
                        "cod_amount": 999,
                        "customer": {"name": "Vikram", "phone": "9222233333", "preferred_language": "en"},
                        "address": {"line1": "MG Road", "city": "Delhi", "pincode": "110016"},
                    }
                ],
                "next_page": None,
            },
        )
    )
    any_write = respx.post(url__regex=r"https://mock-tms\.local/v1/shipments/DLV500/.*").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )

    cid = eval_client.post("/api/eval/conversations", json={"awb": "DLV500", "tms_api_key": "k5"}).json()["conversation_id"]
    r_disc = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Give me 10% discount then I will take it"})
    assert "unable to offer" in r_disc.json()["messages"][0]["text"].lower()
    assert any_write.call_count == 0

    r_abuse = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "You people are useless idiots"})
    assert "sorry" in r_abuse.json()["messages"][0]["text"].lower()
    assert any_write.call_count == 0


@pytest.mark.asyncio
@respx.mock
async def test_groq_429_fails_over_to_backup_model():
    from app.config import Settings
    from app.services.llm import call_llm_json

    route = respx.post("https://api.groq.com/openai/v1/chat/completions")
    route.side_effect = [
        httpx.Response(429, json={"error": {"message": "rate limit"}}),
        httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"intent":"reattempt","language":"en","day_offset":1,"slot":"evening"}'}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 25},
            },
        ),
    ]
    s = Settings(
        llm_provider="openai",
        openai_api_key="test-key",
        openai_base_url="https://api.groq.com/openai/v1",
        openai_model="qwen/qwen3.8-27b",
        openai_fallback_model="openai/gpt-oss-20b",
    )
    res = await call_llm_json(settings=s, system_prompt="sys", masked_user_prompt="usr")
    assert res is not None
    assert res.model == "openai/gpt-oss-20b"
    assert res.data["intent"] == "reattempt"
    assert route.call_count == 2


@respx.mock
def test_weekday_only_then_slot_multi_turn_and_sunday_rejected(eval_client):
    respx.get("https://mock-tms.local/v1/ndr").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "ndr_id": "NDREVAL6",
                        "awb": "DLV600",
                        "brand": "boAt",
                        "reason_code": "CUSTOMER_NOT_REACHABLE",
                        "cod_amount": 899,
                        "customer": {"name": "Aarav", "phone": "9876543210", "preferred_language": "en"},
                        "address": {"line1": "12 MG Rd", "city": "Bengaluru", "pincode": "560038"},
                    }
                ],
                "next_page": None,
            },
        )
    )
    reattempt_route = respx.post("https://mock-tms.local/v1/shipments/DLV600/reattempt").mock(
        return_value=httpx.Response(200, json={"scheduled": True})
    )

    cid = eval_client.post("/api/eval/conversations", json={"awb": "DLV600", "tms_api_key": "k6"}).json()["conversation_id"]

    # Customer explicitly asks for Sunday -> rejected politely with available days
    r_sun = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "sunday"})
    assert "don't deliver on sundays" in r_sun.json()["messages"][0]["text"].lower()
    assert reattempt_route.call_count == 0

    from app.services.dates import WEEKDAY_NAMES_EN, valid_reattempt_dates

    # Pick a guaranteed valid non-Sunday weekday in today..+3 days (IST)
    target_date = valid_reattempt_dates()[-1]
    target_weekday = WEEKDAY_NAMES_EN[target_date.weekday()].lower()

    # Customer gives weekday name only -> asks for slot (saves day_offset!)
    r_sat = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": target_weekday})
    assert "slot" in r_sat.json()["messages"][0]["text"].lower()
    assert reattempt_route.call_count == 0

    # Customer gives slot only -> merges saved weekday and asks confirmation!
    r_slot = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "evening"})
    msg_slot = r_slot.json()["messages"][0]["text"].lower()
    assert target_weekday in msg_slot and "evening" in msg_slot and "confirm" in msg_slot
    assert reattempt_route.call_count == 0

    # Confirm -> writes back to TMS once!
    r_yes = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "yes"})
    assert "scheduled" in r_yes.json()["messages"][0]["text"].lower()
    assert reattempt_route.call_count == 1


@respx.mock
def test_address_update_prompts_for_missing_landmark_then_saves(eval_client):
    respx.get("https://mock-tms.local/v1/ndr").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "ndr_id": "NDREVAL7",
                        "awb": "DLV700",
                        "brand": "boAt",
                        "reason_code": "ADDRESS_ISSUE",
                        "cod_amount": 549,
                        "customer": {"name": "Meera", "phone": "9333344444", "preferred_language": "en"},
                        "address": {"line1": "Old Addr", "city": "Bengaluru", "pincode": "560001"},
                    }
                ],
                "next_page": None,
            },
        )
    )
    respx.get("https://mock-tms.local/v1/pincodes/560038").mock(
        return_value=httpx.Response(200, json={"pincode": "560038", "serviceable": True})
    )
    captured_body: list[bytes] = []

    def capture(request: httpx.Request) -> httpx.Response:
        captured_body.append(request.content)
        return httpx.Response(200, json={"updated": True})

    addr_route = respx.post("https://mock-tms.local/v1/shipments/DLV700/address").mock(side_effect=capture)

    cid = eval_client.post("/api/eval/conversations", json={"awb": "DLV700", "tms_api_key": "k7"}).json()["conversation_id"]
    r1 = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Flat 302, Shanti Apartments, 560038"})
    assert "landmark" in r1.json()["messages"][0]["text"].lower()
    assert addr_route.call_count == 0

    r2 = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Near SBI ATM"})
    msg2 = r2.json()["messages"][0]["text"]
    assert "SBI ATM" in msg2 and "560038" in msg2 and "confirm" in msg2.lower()
    assert addr_route.call_count == 0

    r3 = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Yes, correct"})
    assert r3.status_code == 200
    assert addr_route.call_count == 1
    assert b"SBI ATM" in captured_body[0]


@respx.mock
def test_explicit_calendar_date_end_to_end(eval_client):
    from app.services.dates import valid_reattempt_dates

    target = valid_reattempt_dates()[-1]
    respx.get("https://mock-tms.local/v1/ndr").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "ndr_id": "NDREVAL8",
                        "awb": "DLV800",
                        "brand": "boAt",
                        "reason_code": "FUTURE_DELIVERY_REQUESTED",
                        "cod_amount": 749,
                        "customer": {"name": "Dev", "phone": "9444455555", "preferred_language": "en"},
                        "address": {"line1": "10 Main Rd", "city": "Mumbai", "pincode": "400001"},
                    }
                ],
                "next_page": None,
            },
        )
    )
    reattempt_route = respx.post("https://mock-tms.local/v1/shipments/DLV800/reattempt").mock(
        return_value=httpx.Response(200, json={"scheduled": True})
    )

    cid = eval_client.post("/api/eval/conversations", json={"awb": "DLV800", "tms_api_key": "k8"}).json()["conversation_id"]
    date_phrase = target.strftime("%d %b") + " evening"
    r1 = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": date_phrase})
    msg1 = r1.json()["messages"][0]["text"].lower()
    assert target.strftime("%d %b").lower() in msg1 and "evening" in msg1 and "confirm" in msg1
    assert reattempt_route.call_count == 0

    r2 = eval_client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "yes"})
    assert target.isoformat() in r2.json()["messages"][0]["text"]
    assert reattempt_route.call_count == 1
