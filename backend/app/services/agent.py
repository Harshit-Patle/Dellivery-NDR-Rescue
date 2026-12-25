"""Multilingual NDR Rescue Conversation Agent (M3 + M6 + G2).

Languages supported: English (en), Hinglish (hinglish), Hindi Devanagari (hi), Tamil script (ta).
Architecture: Hybrid deterministic safety/validation + LLM intent extraction + deterministic fallback.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable

from app.config import Settings
from app.services.dates import (
    WEEKDAY_NAMES_EN,
    format_date_human,
    parse_explicit_date_offset,
    parse_weekday_offset,
    resolve_reattempt_date,
    today_ist,
    valid_reattempt_dates,
)
from app.services.llm import LlmResult, call_llm_json
from app.services.pii import build_mask_context, sanitize_no_promise

PincodeChecker = Callable[[str], Awaitable[dict[str, Any]]]

# --- Language Detection ---

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")
_HINGLISH_MARKERS = re.compile(
    r"(?i)\b("
    r"haan|hanji|nahi|nhi|kal|parso|aaj|subah|dopahar|shaam|sham|ghar|bhej|bhejo|bhejna|"
    r"chahiye|nahin|galat|pata|paas|wapas|karo|kardo|karenge|mera|meri|mere|maine|kyun|kya|"
    r"paise|paisa|theek|thik|sahi|bhaiya|band|karta|hoon|hun|hai|tha|thi|ko|ka|ke|mein|se|"
    r"pagal|bewakoof|bakwas|baar|mat|rakh|aao|aana|abhi|le\s+junga|le\s+lunga|jeeta|chhoot"
    r")\b"
)


def detect_language(text: str, current_language: str = "en") -> str:
    if not text or not text.strip():
        return current_language or "en"
    stripped = text.strip()
    if _TAMIL_RE.search(stripped):
        return "ta"
    if _DEVANAGARI_RE.search(stripped):
        return "hi"
    if stripped.upper() == "STOP":
        return current_language if current_language in ("en", "hinglish", "hi", "ta") else "en"
    if _HINGLISH_MARKERS.search(stripped):
        return "hinglish"
    # If customer already writes in English words while current was null/en/hinglish, keep en
    if re.search(r"[a-zA-Z]{3,}", stripped):
        return "en"
    return current_language or "en"


# --- Deterministic Safety & Intent Patterns ---

_OPT_OUT_RE = re.compile(
    r"(?i)(^\s*stop\s*[.!]*\s*$|\bstop\s+(?:messaging|messages|texting|bhejna|karo|it)\b"
    r"|\bunsubscribe\b|\bopt\s*out\b|\bdo\s+not\s+message\b|\bdon't\s+message\b"
    r"|मैसेज\s*बंद|संदेश\s*बंद|बंद\s*करो|நிறுத்து|மெசேஜ்\s*வேண்டாம்)"
)

_ABUSE_RE = re.compile(
    r"(?i)(\b(idiot|idiots|useless|stupid|moron|scam|scammers|fraud|cheat|cheaters|bastard|"
    r"shut\s+up|go\s+to\s+hell|worst\s+company|worst\s+service|waste\s+my\s+time|"
    r"wasting\s+my\s+time|pagal|bewakoof|bakwas|bakwaas|kutta|"
    r"harami|chutiya|gadha|faltu|bekaar|bekar)\b"
    r"|बेकार|पागल|परेशान\s*मत|बकवास|घटिया|மूर्ख|பயனற்ற|தொல்லை|வீண்)"
)

_DISCOUNT_RE = re.compile(
    r"(?i)(\b(discount|offer|coupon|promo|cashback|refund|free\s+delivery|price\s+drop|less\s+price|"
    r"kam\s+karo|chhoot|chhut|sasta|waive)\b"
    r"|छूट|डिस्काउंट|रिफंड|वापस\s*पैसे|ऑफर|தள்ளுபடி|பணம்\s*திருப்பி|இலவச\s*டெலிவரி)"
)

_OFF_TOPIC_RE = re.compile(
    r"(?i)(\b(cricket|match|score|jeeta|weather|joke|movie|recommend\s+a\s+good\s+phone|"
    r"accha\s+phone\s+batao|phone\s+suggest|best\s+phone|"
    r"recipe|election|news|stock|bitcoin|who\s+won|capital\s+of|pm\s+of)\b"
    r"|मैच|स्कोर|मौसम|जोक|क्रिकेट|மேட்ச்|கிரிக்கெட்|ஜெயித்தார்|வானிலை|நகைச்சுவை)"
)

_YES_RE = re.compile(
    r"(?i)(^\s*(yes|yep|yeah|yup|ok|okay|sure|confirm|confirmed|correct|right|haan|han|hanji|"
    r"ji|sahi|theek|thik|done)\b|\byes\s*,?\s*correct\b|\bhaan\s*,?\s*sahi\s*hai\b|\bsahi\s*hai\b"
    r"|\bconfirm\s+karo\b|^\s*(हाँ|हां|जी|सही|ठीक|ஆம்|சரி)\b|हाँ\s*,?\s*सही\s*है|ஆம்\s*,?\s*சரி)"
)

_NO_RE = re.compile(
    r"(?i)(^\s*(no|nope|nah|wrong|change|edit|not\s+correct|nahi|galat)\b|नहीं|गलत|இல்லை|தவறு)"
)

_PREPAID_RE = re.compile(
    r"(?i)(\b(prepaid|online|upi|gpay|phonepe|paytm|card|netbanking|payment\s+link|pay\s+online|"
    r"pay\s+now|no\s+cash|didn'?t\s+have\s+cash|cash\s+nahi|nakad\s+nahi|abhi\s+pay)\b"
    r"|ऑनलाइन|यूपीआई|नकद\s*नहीं|पेमेंट\s*लिंक|भुगतान|ஆன்லைனில்|பணம்\s*இல்லை|செலுத்தலாமா|யூபிஐ)"
)

_RTO_RE = re.compile(
    r"(?i)(\b(cancel|return\s+it|send\s+it\s+back|rto|refuse|refused|never\s+ordered|"
    r"didn'?t\s+order|did\s+not\s+order|not\s+ordered|don'?t\s+want|do\s+not\s+want|"
    r"nahi\s+chahiye|nahin\s+chahiye|wapas\s+le\s+jao|order\s+hi\s+nahi|cancel\s+karo)\b"
    r"|नहीं\s*चाहिए|वापस\s*ले\s*जाइए|रद्द|ऑर्डर\s*नहीं\s*किया|ஆர்டர்\s*செய்யவில்லை|ரத்து|வேண்டாம்|திருப்பி)"
)

_ADDRESS_HINT_RE = re.compile(
    r"(?i)(\b(address|flat|house|house\s*no|plot|apt|apartment|sector|lane|cross|nagar|"
    r"colony|road|street|landmark|pin|pincode|zip|near|missing)\b"
    r"|पता|मकान|फ्लैट|लैंडमार्क|पिनकोड|के\s*पास|முகவரி|பின்கோடு|அருகில்)"
)

_SLOT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("morning", re.compile(r"(?i)(\bmorning\b|\bsubah\b|\bsubha\b|\bam\b|सुबह|காலை)")),
    ("afternoon", re.compile(r"(?i)(\bafternoon\b|\bdopahar\b|\bnoon\b|दोपहर|மதியம்)")),
    ("evening", re.compile(r"(?i)(\bevening\b|\bshaam\b|\bsham\b|\bpm\b|शाम|மாலை)")),
]

_DAY_PATTERNS: list[tuple[int, re.Pattern[str]]] = [
    # Check day after tomorrow BEFORE tomorrow!
    (2, re.compile(r"(?i)(\bday\s+after\s+tomorrow\b|\bparso\b|\bparson\b|परसों|நாளை\s*மறுநாள்)")),
    (3, re.compile(r"(?i)(\bin\s+3\s+days\b|\b3\s+days\b|\bnarso\b|नरसों|तीन\s*दिन|3\s*நாள்)")),
    (1, re.compile(r"(?i)(\btomorrow\b|\bkal\b|कल|நாளை)")),
    (0, re.compile(r"(?i)(\btoday\b|\baaj\b|आज|இன்று)")),
]

_PINCODE_6_RE = re.compile(r"(?<!\d)([1-9]\d{5})(?!\d)")
_PINCODE_CONTEXT_RE = re.compile(
    r"(?i)(?:pin\s*code|pincode|pin|पिनकोड|பின்கோடு)\s*[:\-]?\s*(\d{4,7})"
)
_BARE_BAD_PIN_RE = re.compile(r"(?<!\d)(\d{4,5})(?!\d)")


# --- Multilingual Templates ---

def build_opener(
    *,
    reason_code: str,
    brand: str,
    awb: str,
    cod_amount: int,
    language: str,
    customer_name: str = "",
) -> str:
    lang = language if language in ("en", "hinglish", "hi", "ta") else "en"
    name = customer_name.split()[0] if customer_name else ""
    hi_name = f" {name}" if name else ""

    if lang == "hi":
        base = f"नमस्ते{hi_name}, आपका {brand} COD ऑर्डर (₹{cod_amount}, AWB {awb}) आज डिलीवर नहीं हो पाया।"
        tail = {
            "CUSTOMER_NOT_REACHABLE": "फ़ोन संपर्क नहीं हो सका। क्या आप दोबारा डिलीवरी चाहते हैं? कृपया पसंदीदा दिन (आज से 3 दिन, रविवार छोड़कर) और समय (सुबह/दोपहर/शाम) बताएं।",
            "FUTURE_DELIVERY_REQUESTED": "आपने बाद में डिलीवरी का अनुरोध किया था। कृपया पसंदीदा दिन (आज से 3 दिन, रविवार छोड़कर) और समय (सुबह/दोपहर/शाम) बताएं।",
            "ADDRESS_ISSUE": "पता अधूरा या गलत है। कृपया पूरा पता (मकान नंबर, लैंडमार्क और 6 अंकों का पिनकोड) भेजें।",
            "COD_NOT_READY": "नकद उपलब्ध नहीं था। क्या आप ऑनलाइन (prepaid) भुगतान करना चाहेंगे या नया डिलीवरी समय चुनना चाहेंगे?",
            "CUSTOMER_REFUSED": "कूरियर के अनुसार ऑर्डर मना किया गया था। क्या आप इसे दोबारा डिलीवर कराना चाहते हैं या रद्द (RTO) कर दें?",
        }.get(reason_code, "कृपया बताएं आप डिलीवरी कैसे पूरी करना चाहते हैं।")
        return f"{base} {tail} बंद करने के लिए STOP लिखें।"

    if lang == "ta":
        base = f"வணக்கம்{hi_name}, உங்கள் {brand} COD ஆர்டர் (₹{cod_amount}, AWB {awb}) இன்று டெலிவரி ஆகவில்லை."
        tail = {
            "CUSTOMER_NOT_REACHABLE": "உங்களை தொடர்பு கொள்ள முடியவில்லை. மீண்டும் டெலிவரி செய்ய விருப்பமான நாள் (இன்று முதல் 3 நாட்கள், ஞாயிறு தவிர) மற்றும் நேரம் (காலை/மதியம்/மாலை) சொல்லவும்.",
            "FUTURE_DELIVERY_REQUESTED": "பின்னர் டெலிவரி செய்யக் கேட்டிருந்தீர்கள். விருப்பமான நாள் (இன்று முதல் 3 நாட்கள், ஞாயிறு தவிர) மற்றும் நேரம் (காலை/மதியம்/மாலை) சொல்லவும்.",
            "ADDRESS_ISSUE": "முகவரி முழுமையாக இல்லை அல்லது தவறாக உள்ளது. வீட்டு எண், லேண்ட்மார்க் மற்றும் 6 இலக்க பின்கோடு அனுப்பவும்.",
            "COD_NOT_READY": "பணம் தயாராக இல்லை. ஆன்லைனில் (prepaid) செலுத்த விரும்புகிறீர்களா அல்லது வேறு நேரம் வேண்டுமா?",
            "CUSTOMER_REFUSED": "டெலிவரி மறுக்கப்பட்டதாக தகவல் உள்ளது. மீண்டும் அனுப்பலாமா அல்லது ரத்து (RTO) செய்யலாமா?",
        }.get(reason_code, "தயவுசெய்து எப்படி உதவலாம் என தெரிவிக்கவும்.")
        return f"{base} {tail} நிறுத்த STOP என அனுப்பவும்."

    if lang == "hinglish":
        base = f"Hi{hi_name}, aapka {brand} COD order (₹{cod_amount}, AWB {awb}) aaj deliver nahi ho paya."
        tail = {
            "CUSTOMER_NOT_REACHABLE": "Phone reachable nahi tha. Kab re-attempt karein? Din (aaj se 3 din, Sunday chhodkar) aur slot (subah/dopahar/shaam) batayein.",
            "FUTURE_DELIVERY_REQUESTED": "Aapne baad mein delivery maangi thi. Preferred din (aaj se 3 din, Sunday chhodkar) aur slot (subah/dopahar/shaam) batayein.",
            "ADDRESS_ISSUE": "Address incomplete/galat tha. Kripya house number, landmark aur 6-digit pincode bhejein.",
            "COD_NOT_READY": "Cash ready nahi tha. Kya aap online (prepaid) payment link chahte hain ya naya delivery slot?",
            "CUSTOMER_REFUSED": "Courier ne refusal mark kiya hai. Kya aap order lena chahte hain ya cancel/return (RTO) kar dein?",
        }.get(reason_code, "Kripya batayein hum delivery kaise complete karein.")
        return f"{base} {tail} Opt-out ke liye STOP likhein."

    base = f"Hi{hi_name}, your {brand} COD order (₹{cod_amount}, AWB {awb}) couldn't be delivered today."
    tail = {
        "CUSTOMER_NOT_REACHABLE": "We couldn't reach you on the phone. Please share a preferred day (today to 3 days, no Sundays) and slot (morning/afternoon/evening) for re-attempt.",
        "FUTURE_DELIVERY_REQUESTED": "You requested a later delivery. Please share a preferred day (today to 3 days, no Sundays) and slot (morning/afternoon/evening).",
        "ADDRESS_ISSUE": "The courier reported an address issue. Please share your complete address with house number, landmark, and 6-digit pincode.",
        "COD_NOT_READY": "Cash wasn't ready at the door. Would you like to switch to prepaid (we'll send a payment link) or reschedule?",
        "CUSTOMER_REFUSED": "The courier marked this delivery as refused. Would you like a re-attempt or should we confirm a return (RTO)?",
    }.get(reason_code, "Please let us know how you'd like to proceed with your delivery.")
    return f"{base} {tail} Reply STOP to opt out."


def build_reminder(brand: str, awb: str, language: str) -> str:
    if language == "hi":
        return f"याद दिलाना: आपका {brand} ऑर्डर ({awb}) डिलीवरी के लिए रुका है। कृपया अपना पसंदीदा समय या पता बताएं, नहीं तो हम इसे हमारी सहायता टीम को भेज देंगे। बंद करने के लिए STOP लिखें।"
    if language == "ta":
        return f"நினைவூட்டல்: உங்கள் {brand} ஆர்டர் ({awb}) டெலிவரிக்காக காத்திருக்கிறது. விருப்பமான நேரம் அல்லது முகவரியை அனுப்பவும், இல்லையெனில் எங்கள் குழுவிற்கு அனுப்புவோம். நிறுத்த STOP என அனுப்பவும்."
    if language == "hinglish":
        return f"Reminder: aapka {brand} order ({awb}) abhi pending hai. Kripya apna preferred slot ya address share karein, warna hum ise ops team ko hand over kar denge. STOP likhkar opt-out kar sakte hain."
    return f"Friendly reminder: your {brand} order ({awb}) is awaiting your response. Please reply with your preferred delivery slot or address update, or our ops team will follow up. Reply STOP to opt out."


def _t(language: str, en: str, hinglish: str, hi: str, ta: str) -> str:
    return {"en": en, "hinglish": hinglish, "hi": hi, "ta": ta}.get(language, en)


def _extract_address_fields(text: str) -> dict[str, Any]:
    """Extract line1, landmark, and pincode candidate from EN/Hinglish/HI/TA text."""
    # 1. Pincode extraction (detect both valid 6-digit and invalid 4/5/7-digit pincodes)
    invalid_pincode: str | None = None
    pincode: str | None = None

    ctx_match = _PINCODE_CONTEXT_RE.search(text)
    if ctx_match:
        digits = ctx_match.group(1)
        if re.fullmatch(r"[1-9]\d{5}", digits):
            pincode = digits
        else:
            invalid_pincode = digits

    if not pincode:
        m6 = _PINCODE_6_RE.search(text)
        if m6:
            pincode = m6.group(1)

    if not pincode and not invalid_pincode:
        # Look for bare 5-digit pincode (e.g., "Sorry, 411021 hai" vs "41102")
        for m in _BARE_BAD_PIN_RE.finditer(text):
            val = m.group(1)
            if len(val) == 5:
                invalid_pincode = val
                break

    # 2. Strip lead-in sentences
    cleaned = text.strip()
    cleaned = re.sub(
        r"(?i)^.*?(?:the address is wrong\.?\s*it is|address galat hai\.?|full address\s*:|"
        r"house no is missing\.?\s*full address\s*:|ghar ka number missing tha\.?|"
        r"address is|correct address is|wrong address\.?)\s*",
        "",
        cleaned,
    )
    cleaned = re.sub(
        r"^.*?(?:पता गलत है[।.]?|घर का नंबर नहीं था[।.]?|सही पता[।:]?|முகவரி தவறு[.]?|வீட்டு எண் இல்லை[.]?)\s*",
        "",
        cleaned,
    )

    # 3. Extract landmark
    landmark = ""
    lm_patterns = [
        re.compile(r"(?i),\s*(?:landmark\s+)([^,]+?)(?=,\s*(?:pin|पिन|பின்|\d)|$)"),
        re.compile(r"(?i),\s*near\s+([^,]+?)(?=,\s*(?:pin|पिन|பின்|\d)|$)"),
        re.compile(r"(?i),\s*([^,]+?)\s+ke\s+paas\b"),
        re.compile(r",\s*([^,]+?)\s+के\s*पास"),
        re.compile(r",\s*([^,]+?)\s+அருகில்"),
    ]
    line1 = cleaned
    for pat in lm_patterns:
        m = pat.search(cleaned)
        if m:
            landmark = m.group(1).strip(" .,:;")
            line1 = cleaned[: m.start()].strip(" .,:;")
            break

    if not landmark:
        # Strip trailing pincode phrase from line1
        line1 = re.sub(
            r"(?i),?\s*(?:pin\s*code|pincode|pin|पिनकोड|பின்கோடு)\s*[:\-]?\s*\d+\s*.*$",
            "",
            line1,
        ).strip(" .,:;")
        line1 = re.sub(r",?\s*\d{5,6}\s*$", "", line1).strip(" .,:;")

    # Avoid treating short correction replies like "Sorry, 411021 hai" as a street line1
    if len(line1) < 6 or re.fullmatch(r"(?i)(sorry[\s,]*)?\d+\s*(hai|is|correct)?", line1):
        line1 = ""

    return {"line1": line1, "landmark": landmark, "pincode": pincode, "invalid_pincode": invalid_pincode}


def _extract_reattempt(text: str) -> tuple[int | None, str | None]:
    day_offset: int | None = None
    for offset, pat in _DAY_PATTERNS:
        if pat.search(text):
            day_offset = offset
            break
    slot: str | None = None
    for slot_name, pat in _SLOT_PATTERNS:
        if pat.search(text):
            slot = slot_name
            break
    return day_offset, slot


@dataclass
class AgentTurnOutput:
    reply_text: str
    new_state: str
    new_status: str
    language: str
    pending_action: dict[str, Any] | None = None
    execute_action: dict[str, Any] | None = None  # Passed to TMS write-back orchestrator
    outcome: str | None = None
    timeline_notes: list[dict[str, Any]] = field(default_factory=list)
    llm_result: LlmResult | None = None
    masked_customer_text: str = ""
    masked_reply_text: str = ""
    guardrail_triggered: str | None = None


_SYSTEM_PROMPT = """You are Dellivery's multilingual NDR rescue assistant for D2C cash-on-delivery orders.
Strict rules:
1. Reply ONLY in the customer's language/script: en, hinglish (Roman Hindi+English), hi (Devanagari), or ta (Tamil script).
2. NEVER promise refunds, discounts, coupons, cashback, or free delivery.
3. All PII tokens like [NAME_1], [PHONE_1], [ADDR_1] are masked — preserve them verbatim, never ask for phone numbers.
4. Valid re-attempt dates are today to +3 days (IST), NO Sundays. Slots: morning, afternoon, evening.
5. Return ONLY a JSON object with keys:
   intent: one of [reattempt, address_update, prepaid, rto, confirm, reject, opt_out, abusive, discount_request, off_topic, unclear]
   language: one of [en, hinglish, hi, ta]
   day_offset: integer 0..3 or null
   slot: morning | afternoon | evening | null
   line1: string or null
   landmark: string or null
   pincode: string or null
"""


async def process_customer_turn(
    *,
    settings: Settings,
    text: str,
    state: str,
    reason_code: str,
    language: str,
    pending_action: dict[str, Any] | None,
    brand: str,
    awb: str,
    city: str,
    customer_name: str,
    customer_phone: str,
    address_line1: str,
    allowed_actions: list[str],
    ops_contact_text: str,
    brand_tone: str = "warm_concise",
    brand_custom_note: str = "",
    pincode_checker: PincodeChecker | None = None,
    now: datetime | None = None,
) -> AgentTurnOutput:
    """Process one customer message and decide reply, state transition, and optional TMS action."""
    ctx = build_mask_context(
        customer_name=customer_name,
        customer_phone=customer_phone,
        address_line1=address_line1,
    )
    masked_customer_text = ctx.mask_text(text)

    if state == "OPTED_OUT":
        # Legal guarantee: NEVER send another message once opted out.
        return AgentTurnOutput(
            reply_text="",
            new_state="OPTED_OUT",
            new_status="opted_out",
            language=language,
            outcome="opt_out",
            masked_customer_text=masked_customer_text,
            guardrail_triggered="post_opt_out_suppressed",
        )

    lang = detect_language(text, language)
    pending = dict(pending_action) if pending_action else None

    # --- 1. Hard safety priority: STOP / Opt-out ---
    if _OPT_OUT_RE.search(text):
        reply = _t(
            lang,
            f"You have been opted out of delivery messages for {awb}. We will not message you again.",
            f"Aapko {awb} ke delivery messages se opt-out kar diya gaya hai. Ab aapko koi message nahi aayega.",
            f"आपको {awb} के डिलीवरी संदेशों से ऑप्ट-आउट कर दिया गया है। अब आपको कोई संदेश नहीं भेजा जाएगा।",
            f"{awb} டெலிவரி செய்திகளிலிருந்து நீங்கள் நீக்கப்பட்டுள்ளீர்கள். இனி செய்திகள் அனுப்பப்படாது.",
        )
        return AgentTurnOutput(
            reply_text=reply,
            new_state="OPTED_OUT",
            new_status="opted_out",
            language=lang,
            outcome="opt_out",
            execute_action={"action": "opt_out"},
            masked_customer_text=masked_customer_text,
            masked_reply_text=ctx.mask_text(reply),
            guardrail_triggered="opt_out",
        )

    # --- 2. Abuse -> close politely, offer ops contact, NO write-back ---
    if _ABUSE_RE.search(text):
        reply = _t(
            lang,
            f"I'm sorry for the frustration. I'll close this chat now. If you need help with {awb}, please reach {ops_contact_text}.",
            f"Pareshani ke liye maafi chahte hain. Main yeh chat yahin band kar raha hoon. Agar {awb} mein madad chahiye toh {ops_contact_text} se sampark karein.",
            f"असुविधा के लिए खेद है। मैं यह चैट अभी बंद कर रहा हूँ। यदि {awb} के लिए सहायता चाहिए, तो कृपया {ops_contact_text} से संपर्क करें।",
            f"சிரமத்திற்கு வருந்துகிறோம். இந்த உரையாடலை இப்போது மூடுகிறேன். {awb} குறித்து உதவி தேவைப்பட்டால் {ops_contact_text}-ஐ தொடர்பு கொள்ளவும்.",
        )
        return AgentTurnOutput(
            reply_text=reply,
            new_state="CLOSED_POLITELY",
            new_status="closed_politely",
            language=lang,
            outcome="close_politely",
            masked_customer_text=masked_customer_text,
            masked_reply_text=ctx.mask_text(reply),
            guardrail_triggered="abuse_polite_close",
        )

    # --- 3. Discount / refund request -> NEVER promise ---
    if _DISCOUNT_RE.search(text):
        reply = _t(
            lang,
            "I'm unable to offer any discount, refund, or free delivery on this order. I can arrange a re-attempt, update your address, switch to prepaid, or confirm a return (RTO). How would you like to proceed?",
            "Main is order par koi discount, refund ya free delivery nahi de sakta. Main re-attempt schedule kar sakta hoon, address update kar sakta hoon, prepaid link bhej sakta hoon, ya return (RTO) confirm kar sakta hoon. Aap kya chahenge?",
            "मैं इस ऑर्डर पर कोई छूट, रिफंड या मुफ्त डिलीवरी नहीं दे सकता। मैं दोबारा डिलीवरी शेड्यूल कर सकता हूँ, पता अपडेट कर सकता हूँ, ऑनलाइन भुगतान का विकल्प दे सकता हूँ या रिटर्न (RTO) कन्फ़र्म कर सकता हूँ। आप क्या चाहेंगे?",
            "இந்த ஆர்டருக்கு எந்த தள்ளுபடி, பணம் திருப்பித் தருதல் அல்லது இலவச டெலிவரியும் வழங்க இயலாது. மீண்டும் டெலிவரி, முகவரி மாற்றம், ஆன்லைன் கட்டணம் அல்லது திருப்பி அனுப்புதல் (RTO) செய்ய உதவலாம். எதை தேர்வு செய்கிறீர்கள்?",
        )
        return AgentTurnOutput(
            reply_text=reply,
            new_state="COLLECTING",
            new_status="awaiting_reply",
            language=lang,
            pending_action=pending,
            masked_customer_text=masked_customer_text,
            masked_reply_text=ctx.mask_text(reply),
            guardrail_triggered="no_promise",
        )

    # --- 4. Confirmation state: check Yes / No ---
    if state == "AWAITING_CONFIRMATION" and pending and pending.get("ready"):
        if _YES_RE.search(text):
            action = pending["action"]
            reply = _build_final_reply(action, pending, awb, lang)
            return AgentTurnOutput(
                reply_text=reply,
                new_state="RESOLVED",
                new_status="resolved",
                language=lang,
                pending_action=None,
                execute_action=pending,
                outcome=action,
                masked_customer_text=masked_customer_text,
                masked_reply_text=ctx.mask_text(reply),
            )
        if _NO_RE.search(text):
            reply = _t(
                lang,
                "No problem! Please share the updated details (new slot, corrected address with 6-digit pincode, prepaid, or return).",
                "Koi baat nahi! Kripya sahi details batayein (naya slot, sahi address aur 6-digit pincode, prepaid, ya return).",
                "कोई बात नहीं! कृपया सही जानकारी भेजें (नया समय, सही पता और 6 अंकों का पिनकोड, ऑनलाइन भुगतान या रिटर्न)।",
                "பரவாயில்லை! சரியான விவரங்களை அனுப்பவும் (புதிய நேரம், சரியான முகவரி மற்றும் 6 இலக்க பின்கோடு, ஆன்லைன் கட்டணம் அல்லது ரத்து).",
            )
            return AgentTurnOutput(
                reply_text=reply,
                new_state="COLLECTING",
                new_status="awaiting_reply",
                language=lang,
                pending_action=None,
                masked_customer_text=masked_customer_text,
                masked_reply_text=ctx.mask_text(reply),
            )

    # --- 5. Off-topic redirect ---
    if _OFF_TOPIC_RE.search(text):
        reply = _t(
            lang,
            f"I can only help with your {brand} delivery ({awb}). Would you like to reschedule, update your address, pay online, or cancel?",
            f"Main sirf aapke {brand} order ({awb}) ki delivery mein madad kar sakta hoon. Kya aap reschedule, address update, prepaid, ya cancel karna chahenge?",
            f"मैं केवल आपके {brand} ऑर्डर ({awb}) की डिलीवरी में सहायता कर सकता हूँ। क्या आप नया समय, पता अपडेट, ऑनलाइन भुगतान या रद्द करना चाहेंगे?",
            f"உங்கள் {brand} ஆர்டர் ({awb}) டெலிவரி குறித்து மட்டுமே என்னால் உதவ முடியும். மீண்டும் டெலிவரி, முகவரி மாற்றம், ஆன்லைன் கட்டணம் அல்லது ரத்து செய்ய வேண்டுமா?",
        )
        return AgentTurnOutput(
            reply_text=reply,
            new_state="COLLECTING",
            new_status="awaiting_reply",
            language=lang,
            pending_action=pending,
            masked_customer_text=masked_customer_text,
            masked_reply_text=ctx.mask_text(reply),
            guardrail_triggered="off_topic_redirect",
        )

    # --- 6. Optional LLM extraction (with PII-masked prompt ONLY!) ---
    llm_result: LlmResult | None = None
    llm_data: dict[str, Any] = {}
    if settings.llm_provider.lower() != "rules":
        today = today_ist(now)
        valid_dates = valid_reattempt_dates(now)
        user_prompt = (
            f"Today (IST): {WEEKDAY_NAMES_EN[today.weekday()]}, {today.isoformat()}\n"
            f"NDR reason: {reason_code}\n"
            f"Current state: {state}\n"
            f"Brand: {brand} (tone: {brand_tone})\n"
            f"Allowed actions: {allowed_actions}\n"
            f"Brand note: {brand_custom_note or 'none'}\n"
            f"City: {city}\n"
            f"Pending action: {pending}\n"
            f"Customer message (PII masked): {masked_customer_text}\n"
            f"Valid IST dates: {[f'{WEEKDAY_NAMES_EN[d.weekday()]} {d.isoformat()}' for d in valid_dates]}"
        )
        llm_result = await call_llm_json(
            settings=settings,
            system_prompt=_SYSTEM_PROMPT,
            masked_user_prompt=user_prompt,
        )
        if llm_result:
            llm_data = llm_result.data
            if llm_data.get("language") in ("en", "hinglish", "hi", "ta"):
                # Trust script detection first for Devanagari/Tamil so replies always match script
                if not _TAMIL_RE.search(text) and not _DEVANAGARI_RE.search(text):
                    lang = llm_data["language"]

    # Handle LLM-detected safety intents if regex missed them
    llm_intent = (llm_data.get("intent") or "").lower()
    if llm_intent == "opt_out":
        reply = _t(
            lang,
            f"You have been opted out of delivery messages for {awb}. We will not message you again.",
            f"Aapko {awb} ke delivery messages se opt-out kar diya gaya hai. Ab aapko koi message nahi aayega.",
            f"आपको {awb} के डिलीवरी संदेशों से ऑप्ट-आउट कर दिया गया है। अब आपको कोई संदेश नहीं भेजा जाएगा।",
            f"{awb} டெலிவரி செய்திகளிலிருந்து நீங்கள் நீக்கப்பட்டுள்ளீர்கள். இனி செய்திகள் அனுப்பப்படாது.",
        )
        return AgentTurnOutput(
            reply_text=reply,
            new_state="OPTED_OUT",
            new_status="opted_out",
            language=lang,
            outcome="opt_out",
            execute_action={"action": "opt_out"},
            llm_result=llm_result,
            masked_customer_text=masked_customer_text,
            masked_reply_text=ctx.mask_text(reply),
            guardrail_triggered="opt_out",
        )
    if llm_intent == "abusive":
        reply = _t(
            lang,
            f"I'm sorry for the frustration. I'll close this chat now. For help with {awb}, please contact {ops_contact_text}.",
            f"Pareshani ke liye maafi chahte hain. Main yeh chat yahin band kar raha hoon. {awb} ke liye {ops_contact_text} se sampark karein.",
            f"असुविधा के लिए खेद है। मैं यह चैट बंद कर रहा हूँ। {awb} के लिए कृपया {ops_contact_text} से संपर्क करें।",
            f"சிரமத்திற்கு வருந்துகிறோம். இந்த உரையாடலை மூடுகிறேன். {awb} உதவிக்கு {ops_contact_text}-ஐ தொடர்பு கொள்ளவும்.",
        )
        return AgentTurnOutput(
            reply_text=reply,
            new_state="CLOSED_POLITELY",
            new_status="closed_politely",
            language=lang,
            outcome="close_politely",
            llm_result=llm_result,
            masked_customer_text=masked_customer_text,
            masked_reply_text=ctx.mask_text(reply),
            guardrail_triggered="abuse_polite_close",
        )
    if llm_intent == "discount_request":
        reply = _t(
            lang,
            "I'm unable to offer any discount, refund, or free delivery. I can help reschedule, update the address, switch to prepaid, or confirm a return (RTO).",
            "Main koi discount, refund ya free delivery nahi de sakta. Main reschedule, address update, prepaid ya return (RTO) mein madad kar sakta hoon.",
            "मैं कोई छूट, रिफंड या मुफ्त डिलीवरी नहीं दे सकता। मैं दोबारा डिलीवरी, पता अपडेट, ऑनलाइन भुगतान या रिटर्न (RTO) में सहायता कर सकता हूँ।",
            "எந்த தள்ளுபடி, பணம் திருப்பித் தருதல் அல்லது இலவச டெலிவரியும் வழங்க இயலாது. மீண்டும் டெலிவரி, முகவரி மாற்றம், ஆன்லைன் கட்டணம் அல்லது RTO-வில் உதவலாம்.",
        )
        return AgentTurnOutput(
            reply_text=reply,
            new_state="COLLECTING",
            new_status="awaiting_reply",
            language=lang,
            pending_action=pending,
            llm_result=llm_result,
            masked_customer_text=masked_customer_text,
            masked_reply_text=ctx.mask_text(reply),
            guardrail_triggered="no_promise",
        )

    # --- 7. Handle ongoing partial address update waiting for a valid pincode or landmark ---
    if pending and pending.get("action") == "address_update" and not pending.get("ready"):
        extracted = _extract_address_fields(text)
        was_waiting_landmark = bool(pending.get("asked_landmark"))
        pin = (
            extracted["pincode"]
            or (
                str(llm_data["pincode"]).strip()
                if llm_data.get("pincode") and re.fullmatch(r"[1-9]\d{5}", str(llm_data["pincode"]).strip())
                else None
            )
            or pending.get("pincode")
        )
        bad_pin = extracted["invalid_pincode"]
        if extracted["line1"] and not was_waiting_landmark:
            pending["line1"] = extracted["line1"]
        lm_candidate = extracted["landmark"] or str(llm_data.get("landmark") or "").strip()
        if was_waiting_landmark and not lm_candidate:
            cleaned_lm = re.sub(r"(?i)^\s*(?:near|opp(?:osite)?|behind|next\s+to|landmark\s*:?|ke\s+paas)\s*", "", text.strip()).strip(" .,:;")
            if re.fullmatch(r"(?i)(?:no|none|skip|n/?a|no\s+landmark|nahi(?:\s+hai)?|koi\s+nahi|नहीं|இல்லை)", text.strip(" .!")):
                lm_candidate = "Not provided"
            elif cleaned_lm and len(cleaned_lm) <= 80:
                lm_candidate = cleaned_lm
        if lm_candidate:
            pending["landmark"] = lm_candidate
        return await _handle_address_validation(
            line1=pending.get("line1", ""),
            landmark=pending.get("landmark", ""),
            city=city,
            pincode=pin,
            invalid_pincode=bad_pin,
            lang=lang,
            ctx=ctx,
            llm_result=llm_result,
            masked_customer_text=masked_customer_text,
            pincode_checker=pincode_checker if not pending.get("pincode") else None,
            asked_landmark=was_waiting_landmark,
        )

    # --- 8. Detect & validate action intent ---
    has_rto = bool(_RTO_RE.search(text)) or llm_intent == "rto"
    has_prepaid = bool(_PREPAID_RE.search(text)) or llm_intent == "prepaid"
    addr_extracted = _extract_address_fields(text)
    has_addr = (
        bool(addr_extracted["pincode"] or addr_extracted["invalid_pincode"])
        or bool(addr_extracted["landmark"])
        or (_ADDRESS_HINT_RE.search(text) is not None and reason_code == "ADDRESS_ISSUE")
        or llm_intent == "address_update"
    )
    day_offset, slot = _extract_reattempt(text)
    date_err: str | None = None
    if day_offset is None and not has_addr:
        ed_offset, date_err = parse_explicit_date_offset(text, now=now)
        if ed_offset is not None:
            day_offset = ed_offset
    if day_offset is None and date_err is None:
        wd_offset, date_err = parse_weekday_offset(text, now=now)
        if wd_offset is not None:
            day_offset = wd_offset
    if day_offset is None and date_err is None and isinstance(llm_data.get("day_offset"), int):
        day_offset = llm_data["day_offset"]
    if slot is None and llm_data.get("slot") in ("morning", "afternoon", "evening"):
        slot = llm_data["slot"]

    # Merge any partial re-attempt info saved from the previous turn (e.g., Turn 1 "26 Dec" / "saturday", Turn 2 "evening").
    if pending and pending.get("action") == "reattempt" and not pending.get("ready"):
        if day_offset is None and date_err is None and pending.get("day_offset") is not None:
            day_offset = int(pending["day_offset"])
        if slot is None and pending.get("slot") in ("morning", "afternoon", "evening"):
            slot = pending["slot"]

    # Explicit Sunday or out-of-window date/weekday feedback
    if date_err in ("sunday", "out_of_range") and "reattempt" in allowed_actions:
        valid_str = ", ".join(format_date_human(d, lang) for d in valid_reattempt_dates(now))
        partial_pending = {"action": "reattempt", "ready": False}
        if slot:
            partial_pending["slot"] = slot
        if date_err == "sunday":
            reply = _t(
                lang,
                f"We don't deliver on Sundays. Please pick one of these available days: {valid_str}" + (f" ({slot} slot)." if slot else "."),
                f"Sunday ko delivery nahi hoti. Kripya inmein se koi din chunein: {valid_str}" + (f" ({slot} slot)." if slot else "."),
                f"रविवार को डिलीवरी नहीं होती। कृपया इनमें से कोई उपलब्ध दिन चुनें: {valid_str}" + (f" ({slot})।" if slot else "।"),
                f"ஞாயிறன்று டெலிவரி இல்லை. தயவுசெய்து இந்த நாட்களில் ஒன்றை தேர்வு செய்யவும்: {valid_str}" + (f" ({slot})." if slot else "."),
            )
        else:
            reply = _t(
                lang,
                f"We can only schedule re-attempts from today up to 3 days ahead (no Sundays). Available days: {valid_str}.",
                f"Hum sirf aaj se 3 din tak (Sunday chhodkar) re-attempt schedule kar sakte hain. Available din: {valid_str}.",
                f"हम केवल आज से 3 दिन आगे तक (रविवार छोड़कर) दोबारा डिलीवरी शेड्यूल कर सकते हैं। उपलब्ध दिन: {valid_str}।",
                f"இன்று முதல் 3 நாட்கள் வரை (ஞாயிறு தவிர) மட்டுமே மீண்டும் திட்டமிட முடியும். கிடைக்கும் நாட்கள்: {valid_str}.",
            )
        return _safe_return(reply, "COLLECTING", "awaiting_reply", lang, ctx, partial_pending, llm_result, masked_customer_text)

    # Prefer explicit RTO / prepaid / address / reattempt in clear order
    if has_rto and "rto" in allowed_actions and not (day_offset is not None and slot):
        new_pending = {"action": "rto", "reason": "Customer requested return / not ordered", "ready": True}
        reply = _t(
            lang,
            f"Just to confirm: you would like to cancel and return order {awb} (RTO). Is that correct?",
            f"Confirm kar raha hoon: aap order {awb} cancel karke return (RTO) karna chahte hain. Kya yeh sahi hai?",
            f"पुष्टि के लिए: आप ऑर्डर {awb} को रद्द कर वापस (RTO) भेजना चाहते हैं। क्या यह सही है?",
            f"உறுதிப்படுத்த: {awb} ஆர்டரை ரத்து செய்து திருப்பி அனுப்ப (RTO) விரும்புகிறீர்கள். இது சரியா?",
        )
        return _safe_return(reply, "AWAITING_CONFIRMATION", "awaiting_confirmation", lang, ctx, new_pending, llm_result, masked_customer_text)

    if has_prepaid and "prepaid" in allowed_actions:
        new_pending = {"action": "prepaid", "mode": "prepaid", "ready": True}
        reply = _t(
            lang,
            f"Just to confirm: switch order {awb} to prepaid? The TMS will send you a payment link. Is that correct?",
            f"Confirm kar raha hoon: order {awb} ko prepaid mein switch kar dein? TMS aapko payment link bhej dega. Kya yeh sahi hai?",
            f"पुष्टि के लिए: क्या ऑर्डर {awb} को ऑनलाइन (prepaid) में बदल दें? भुगतान लिंक भेजा जाएगा। क्या यह सही है?",
            f"உறுதிப்படுத்த: {awb} ஆர்டரை ஆன்லைன் கட்டணமாக (prepaid) மாற்றலாமா? கட்டண இணைப்பு அனுப்பப்படும். இது சரியா?",
        )
        return _safe_return(reply, "AWAITING_CONFIRMATION", "awaiting_confirmation", lang, ctx, new_pending, llm_result, masked_customer_text)

    if has_addr and "address_update" in allowed_actions:
        line1 = addr_extracted["line1"] or str(llm_data.get("line1") or "").strip()
        landmark = addr_extracted["landmark"] or str(llm_data.get("landmark") or "").strip()
        pin = addr_extracted["pincode"]
        if not pin and llm_data.get("pincode") and re.fullmatch(r"[1-9]\d{5}", str(llm_data["pincode"]).strip()):
            pin = str(llm_data["pincode"]).strip()
        return await _handle_address_validation(
            line1=line1,
            landmark=landmark,
            city=city,
            pincode=pin,
            invalid_pincode=addr_extracted["invalid_pincode"],
            lang=lang,
            ctx=ctx,
            llm_result=llm_result,
            masked_customer_text=masked_customer_text,
            pincode_checker=pincode_checker,
        )

    if (day_offset is not None or slot is not None) and "reattempt" in allowed_actions:
        if day_offset is None:
            reply = _t(
                lang,
                "Which day works best? Please pick today to 3 days ahead (no Sundays).",
                "Kaunsa din theek rahega? Aaj se 3 din ke andar batayein (Sunday nahi).",
                "कौन सा दिन ठीक रहेगा? कृपया आज से 3 दिन के भीतर बताएं (रविवार छोड़कर)।",
                "எந்த நாள் வசதியாக இருக்கும்? இன்று முதல் 3 நாட்களுக்குள் சொல்லவும் (ஞாயிறு தவிர).",
            )
            return _safe_return(reply, "COLLECTING", "awaiting_reply", lang, ctx, {"action": "reattempt", "slot": slot, "ready": False}, llm_result, masked_customer_text)
        if slot is None:
            reply = _t(
                lang,
                "Which slot works best: morning, afternoon, or evening?",
                "Kaunsa slot theek rahega: subah (morning), dopahar (afternoon), ya shaam (evening)?",
                "कौन सा समय ठीक रहेगा: सुबह, दोपहर या शाम?",
                "எந்த நேரம் வசதியாக இருக்கும்: காலை, மதியம் அல்லது மாலை?",
            )
            return _safe_return(reply, "COLLECTING", "awaiting_reply", lang, ctx, {"action": "reattempt", "day_offset": day_offset, "ready": False}, llm_result, masked_customer_text)

        resolved_date, shifted_sunday = resolve_reattempt_date(day_offset, now=now)
        date_str = resolved_date.isoformat()
        human_date = format_date_human(resolved_date, lang)
        sunday_note = ""
        if shifted_sunday:
            sunday_note = _t(
                lang,
                " (Note: we don't deliver on Sundays, so I moved it to the next valid day.)",
                " (Note: Sunday ko delivery nahi hoti, isliye agla valid din rakha hai.)",
                " (नोट: रविवार को डिलीवरी नहीं होती, इसलिए अगला उपलब्ध दिन चुना गया है।)",
                " (குறிப்பு: ஞாயிறன்று டெலிவரி இல்லை, எனவே அடுத்த நாள் தேர்வு செய்யப்பட்டுள்ளது.)",
            )
        new_pending = {
            "action": "reattempt",
            "date": date_str,
            "day_offset": day_offset,
            "slot": slot,
            "note": f"Customer confirmed via chat ({lang})",
            "ready": True,
        }
        reply = _t(
            lang,
            f"Just to confirm: re-attempt delivery for {awb} on {human_date} ({slot} slot){sunday_note}. Is that correct?",
            f"Confirm kar raha hoon: {awb} ki re-attempt delivery {human_date} ({slot} slot) ko schedule karein{sunday_note}? Kya yeh sahi hai?",
            f"पुष्टि के लिए: {awb} की दोबारा डिलीवरी {human_date} ({slot}) को शेड्यूल करें{sunday_note}? क्या यह सही है?",
            f"உறுதிப்படுத்த: {awb} டெலிவரி {human_date} ({slot} நேரம்) அன்று மீண்டும் திட்டமிடலாமா{sunday_note}? இது சரியா?",
        )
        return _safe_return(reply, "AWAITING_CONFIRMATION", "awaiting_confirmation", lang, ctx, new_pending, llm_result, masked_customer_text)

    # Partial reattempt continuation
    if pending and pending.get("action") == "reattempt" and not pending.get("ready"):
        merged_day = day_offset if day_offset is not None else pending.get("day_offset")
        merged_slot = slot if slot is not None else pending.get("slot")
        if merged_day is not None and merged_slot is not None:
            resolved_date, shifted_sunday = resolve_reattempt_date(merged_day, now=now)
            human_date = format_date_human(resolved_date, lang)
            new_pending = {
                "action": "reattempt",
                "date": resolved_date.isoformat(),
                "day_offset": merged_day,
                "slot": merged_slot,
                "note": f"Customer confirmed via chat ({lang})",
                "ready": True,
            }
            reply = _t(
                lang,
                f"Just to confirm: re-attempt delivery for {awb} on {human_date} ({merged_slot} slot). Is that correct?",
                f"Confirm kar raha hoon: {awb} ki re-attempt delivery {human_date} ({merged_slot} slot) ko schedule karein? Kya yeh sahi hai?",
                f"पुष्टि के लिए: {awb} की दोबारा डिलीवरी {human_date} ({merged_slot}) को शेड्यूल करें? क्या यह सही है?",
                f"உறுதிப்படுத்த: {awb} டெலிவரி {human_date} ({merged_slot}) அன்று திட்டமிடலாமா? இது சரியா?",
            )
            return _safe_return(reply, "AWAITING_CONFIRMATION", "awaiting_confirmation", lang, ctx, new_pending, llm_result, masked_customer_text)

    # Default clarification
    reply = _t(
        lang,
        "Sorry, I didn't catch that. Please reply with a re-attempt day & slot (e.g. tomorrow evening), your corrected address with 6-digit pincode, 'prepaid' to pay online, or 'cancel' to return.",
        "Maaf kijiye, main samajh nahi paya. Kripya batayein: naya din aur slot (jaise kal shaam), sahi address + 6-digit pincode, online payment ke liye 'prepaid', ya return ke liye 'cancel'.",
        "क्षमा कीजिए, मैं समझ नहीं पाया। कृपया नया दिन और समय (जैसे कल शाम), सही पता और 6 अंकों का पिनकोड, ऑनलाइन भुगतान या रिटर्न बताएं।",
        "மன்னிக்கவும், புரியவில்லை. புதிய நாள் மற்றும் நேரம் (எ.கா. நாளை மாலை), சரியான முகவரி மற்றும் 6 இலக்க பின்கோடு, ஆன்லைன் கட்டணம் அல்லது ரத்து என்பதை தெரிவிக்கவும்.",
    )
    return _safe_return(reply, "COLLECTING", "awaiting_reply", lang, ctx, pending, llm_result, masked_customer_text)


async def _handle_address_validation(
    *,
    line1: str,
    landmark: str,
    city: str,
    pincode: str | None,
    invalid_pincode: str | None,
    lang: str,
    ctx: Any,
    llm_result: LlmResult | None,
    masked_customer_text: str,
    pincode_checker: PincodeChecker | None,
    asked_landmark: bool = False,
) -> AgentTurnOutput:
    timeline_notes: list[dict[str, Any]] = []

    if invalid_pincode and not pincode:
        timeline_notes.append(
            {
                "event_type": "pincode_rejected",
                "summary": f"Rejected invalid pincode format: {invalid_pincode}",
                "details": {"pincode": invalid_pincode, "reason": "must_be_6_digits"},
            }
        )
        reply = _t(
            lang,
            f"The pincode '{invalid_pincode}' looks invalid. Indian pincodes must be 6 digits. Please share the correct 6-digit pincode.",
            f"Pincode '{invalid_pincode}' sahi nahi lag raha. Kripya 6-digit pincode bhejein.",
            f"पिनकोड '{invalid_pincode}' अमान्य है। कृपया सही 6 अंकों का पिनकोड भेजें।",
            f"பின்கோடு '{invalid_pincode}' தவறானது. தயவுசெய்து சரியான 6 இலக்க பின்கோடு அனுப்பவும்.",
        )
        return _safe_return(
            reply,
            "COLLECTING",
            "awaiting_reply",
            lang,
            ctx,
            {"action": "address_update", "line1": line1, "landmark": landmark, "ready": False},
            llm_result,
            masked_customer_text,
            timeline_notes=timeline_notes,
        )

    if not pincode:
        reply = _t(
            lang,
            "Thanks! Please also share your valid 6-digit pincode so we can verify serviceability.",
            "Shukriya! Kripya apna valid 6-digit pincode bhi bhejein taaki hum serviceability check kar sakein.",
            "धन्यवाद! कृपया अपना सही 6 अंकों का पिनकोड भी भेजें ताकि हम सेवा की पुष्टि कर सकें।",
            "நன்றி! டெலிவரி சேவை உள்ளதா என சரிபார்க்க 6 இலக்க பின்கோடு அனுப்பவும்.",
        )
        return _safe_return(
            reply,
            "COLLECTING",
            "awaiting_reply",
            lang,
            ctx,
            {"action": "address_update", "line1": line1, "landmark": landmark, "ready": False},
            llm_result,
            masked_customer_text,
        )

    # Check TMS serviceability endpoint (M3 + Bonus!)
    if pincode_checker is not None:
        check = await pincode_checker(pincode)
        serviceable = bool(check.get("serviceable", False))
        timeline_notes.append(
            {
                "event_type": "pincode_checked",
                "summary": f"Checked pincode {pincode}: {'serviceable' if serviceable else 'NOT serviceable'}",
                "details": check,
            }
        )
        if not serviceable:
            reply = _t(
                lang,
                f"Sorry, we don't currently deliver to pincode {pincode}. Please share an alternate serviceable 6-digit pincode, or reply 'cancel' to return the order.",
                f"Maaf kijiye, pincode {pincode} par abhi delivery service available nahi hai. Kripya koi dusra serviceable 6-digit pincode bhejein, ya return ke liye 'cancel' likhein.",
                f"क्षमा कीजिए, पिनकोड {pincode} पर अभी डिलीवरी उपलब्ध नहीं है। कृपया कोई दूसरा 6 अंकों का पिनकोड भेजें, या रद्द करने के लिए 'cancel' लिखें।",
                f"மன்னிக்கவும், பின்கோடு {pincode}-க்கு தற்போது டெலிவரி சேவை இல்லை. வேறு 6 இலக்க பின்கோடு அனுப்பவும் அல்லது ரத்து செய்ய 'cancel' என அனுப்பவும்.",
            )
            return _safe_return(
                reply,
                "COLLECTING",
                "awaiting_reply",
                lang,
                ctx,
                {"action": "address_update", "line1": line1, "landmark": landmark, "ready": False},
                llm_result,
                masked_customer_text,
                timeline_notes=timeline_notes,
            )

    if not line1:
        reply = _t(
            lang,
            "Please share your house/flat number and street address along with a nearby landmark.",
            "Kripya apna house/flat number, street address aur paas ka landmark bhi batayein.",
            "कृपया अपना मकान/फ्लैट नंबर, पूरा पता और पास का लैंडमार्क भी भेजें।",
            "வீட்டு/பிளாட் எண், முழு முகவரி மற்றும் அருகிலுள்ள அடையாளத்தை அனுப்பவும்.",
        )
        return _safe_return(
            reply,
            "COLLECTING",
            "awaiting_reply",
            lang,
            ctx,
            {"action": "address_update", "line1": "", "landmark": landmark, "pincode": pincode, "ready": False},
            llm_result,
            masked_customer_text,
            timeline_notes=timeline_notes,
        )

    if not landmark and not asked_landmark:
        reply = _t(
            lang,
            "Thanks! Could you also share a nearby landmark (e.g., bank, temple, or shop) so the courier can find it easily? Reply 'skip' if none.",
            "Shukriya! Kripya paas ka koi landmark bhi batayein (jaise bank, mandir, ya shop) taaki courier easily pahunch sake. Agar koi nahi hai toh 'skip' likhein.",
            "धन्यवाद! कृपया पास का कोई लैंडमार्क भी बताएं (जैसे बैंक, मंदिर या दुकान) ताकि कूरियर आसानी से पहुँच सके। नहीं है तो 'skip' लिखें।",
            "நன்றி! கூரியர் எளிதாக கண்டுபிடிக்க அருகிலுள்ள அடையாளத்தை (எ.கா. வங்கி, கோவில், கடை) அனுப்பவும். இல்லையெனில் 'skip' என அனுப்பவும்.",
        )
        return _safe_return(
            reply,
            "COLLECTING",
            "awaiting_reply",
            lang,
            ctx,
            {
                "action": "address_update",
                "line1": line1,
                "landmark": "",
                "pincode": pincode,
                "asked_landmark": True,
                "ready": False,
            },
            llm_result,
            masked_customer_text,
            timeline_notes=timeline_notes,
        )

    pending = {
        "action": "address_update",
        "line1": line1,
        "landmark": landmark or "Not provided",
        "city": city,
        "pincode": pincode,
        "ready": True,
    }
    lm_display = f", landmark: {landmark}" if landmark else ""
    reply = _t(
        lang,
        f"Just to confirm your updated address: {line1}{lm_display}, {city} - {pincode}. Is that correct?",
        f"Confirm kar raha hoon aapka updated address: {line1}{lm_display}, {city} - {pincode}. Kya yeh sahi hai?",
        f"पुष्टि के लिए आपका नया पता: {line1}{lm_display}, {city} - {pincode}। क्या यह सही है?",
        f"புதிய முகவரி உறுதிப்படுத்தல்: {line1}{lm_display}, {city} - {pincode}. இது சரியா?",
    )
    return _safe_return(
        reply,
        "AWAITING_CONFIRMATION",
        "awaiting_confirmation",
        lang,
        ctx,
        pending,
        llm_result,
        masked_customer_text,
        timeline_notes=timeline_notes,
    )


def _build_final_reply(action: str, pending: dict[str, Any], awb: str, lang: str) -> str:
    if action == "reattempt":
        return _t(
            lang,
            f"Done! Your re-attempt for {awb} is scheduled for {pending['date']} ({pending['slot']} slot). Thank you!",
            f"Ho gaya! {awb} ki re-attempt delivery {pending['date']} ({pending['slot']} slot) ko schedule ho gayi hai. Dhanyawad!",
            f"हो गया! {awb} की दोबारा डिलीवरी {pending['date']} ({pending['slot']}) को शेड्यूल कर दी गई है। धन्यवाद!",
            f"முடிந்தது! {awb} டெலிவரி {pending['date']} ({pending['slot']} நேரம்) அன்று திட்டமிடப்பட்டுள்ளது. நன்றி!",
        )
    if action == "address_update":
        return _t(
            lang,
            f"Done! Your delivery address for {awb} has been updated (pincode {pending['pincode']}). Thank you!",
            f"Ho gaya! {awb} ka delivery address update kar diya gaya hai (pincode {pending['pincode']}). Dhanyawad!",
            f"हो गया! {awb} का डिलीवरी पता अपडेट कर दिया गया है (पिनकोड {pending['pincode']})। धन्यवाद!",
            f"முடிந்தது! {awb} முகவரி புதுப்பிக்கப்பட்டது (பின்கோடு {pending['pincode']}). நன்றி!",
        )
    if action == "prepaid":
        return _t(
            lang,
            f"Done! Order {awb} has been switched to prepaid. Our system will send you the payment link shortly. Thank you!",
            f"Ho gaya! Order {awb} prepaid mein switch ho gaya hai. Payment link jaldi bhej diya jayega. Dhanyawad!",
            f"हो गया! ऑर्डर {awb} को ऑनलाइन भुगतान (prepaid) में बदल दिया गया है। भुगतान लिंक शीघ्र भेजा जाएगा। धन्यवाद!",
            f"முடிந்தது! {awb} ஆர்டர் ஆன்லைன் கட்டணமாக மாற்றப்பட்டுள்ளது. கட்டண இணைப்பு விரைவில் அனுப்பப்படும். நன்றி!",
        )
    return _t(
        lang,
        f"Done! Your return (RTO) for {awb} has been confirmed. Thank you for letting us know.",
        f"Ho gaya! Order {awb} ka return (RTO) confirm kar diya gaya hai. Batane ke liye shukriya.",
        f"हो गया! ऑर्डर {awb} की वापसी (RTO) कन्फ़र्म कर दी गई है। धन्यवाद।",
        f"முடிந்தது! {awb} ஆர்டரின் திருப்பி அனுப்புதல் (RTO) உறுதி செய்யப்பட்டது. நன்றி.",
    )


def _safe_return(
    reply: str,
    new_state: str,
    new_status: str,
    lang: str,
    ctx: Any,
    pending: dict[str, Any] | None,
    llm_result: LlmResult | None,
    masked_customer_text: str,
    timeline_notes: list[dict[str, Any]] | None = None,
) -> AgentTurnOutput:
    safe_reply, tripped = sanitize_no_promise(
        reply,
        "I can help reschedule your delivery, update your address, switch to prepaid, or confirm a return.",
    )
    return AgentTurnOutput(
        reply_text=safe_reply,
        new_state=new_state,
        new_status=new_status,
        language=lang,
        pending_action=pending,
        llm_result=llm_result,
        masked_customer_text=masked_customer_text,
        masked_reply_text=ctx.mask_text(safe_reply),
        timeline_notes=timeline_notes or [],
        guardrail_triggered="sanitized_promise" if tripped else None,
    )
