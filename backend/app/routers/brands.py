"""G2: Per-brand config API (tone, allowed actions, languages)."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import BrandConfig, NdrEvent
from app.schemas import BrandConfigDTO

router = APIRouter(prefix="/api/brands", tags=["brands"])

DEFAULT_BRANDS = [
    ("boAt", "warm_concise", ["reattempt", "address_update", "prepaid", "rto"], ["en", "hinglish", "hi", "ta"]),
    ("Bewakoof", "friendly_casual", ["reattempt", "address_update", "prepaid", "rto"], ["en", "hinglish", "hi"]),
    ("Wakefit", "empathetic_formal", ["reattempt", "address_update", "prepaid", "rto"], ["en", "hinglish", "hi", "ta"]),
    ("Mamaearth", "warm_concise", ["reattempt", "address_update", "prepaid", "rto"], ["en", "hinglish", "hi", "ta"]),
    ("Plum", "warm_concise", ["reattempt", "address_update", "prepaid", "rto"], ["en", "hinglish", "hi", "ta"]),
    ("Snitch", "friendly_casual", ["reattempt", "address_update", "prepaid", "rto"], ["en", "hinglish", "hi", "ta"]),
    ("The Souled Store", "friendly_casual", ["reattempt", "address_update", "prepaid", "rto"], ["en", "hinglish", "hi", "ta"]),
    ("Bombay Shaving Co", "warm_concise", ["reattempt", "address_update", "prepaid", "rto"], ["en", "hinglish", "hi", "ta"]),
    ("Lenskart Lite", "empathetic_formal", ["reattempt", "address_update", "prepaid", "rto"], ["en", "hinglish", "hi", "ta"]),
    ("Sugar Cosmetics", "warm_concise", ["reattempt", "address_update", "prepaid", "rto"], ["en", "hinglish", "hi", "ta"]),
]


@router.get("", response_model=list[BrandConfigDTO])
def list_brands(db: Session = Depends(get_db)) -> list[BrandConfigDTO]:
    existing_rows = db.execute(select(BrandConfig)).scalars().all()
    existing_names = {r.brand_name for r in existing_rows}
    changed = False

    # Ensure all 10 pilot brands exist
    for name, tone, actions, langs in DEFAULT_BRANDS:
        if name not in existing_names:
            db.add(
                BrandConfig(
                    brand_name=name,
                    tone=tone,
                    allowed_actions=actions,
                    allowed_languages=langs,
                )
            )
            existing_names.add(name)
            changed = True

    # Auto-discover any extra brand seen in synced NDR events
    ndr_brands = db.execute(
        select(NdrEvent.brand).where(NdrEvent.brand.is_not(None), NdrEvent.brand != "").distinct()
    ).scalars().all()
    for bname in ndr_brands:
        clean = bname.strip()
        if clean and clean not in existing_names:
            db.add(
                BrandConfig(
                    brand_name=clean,
                    tone="warm_concise",
                    allowed_actions=["reattempt", "address_update", "prepaid", "rto"],
                    allowed_languages=["en", "hinglish", "hi", "ta"],
                )
            )
            existing_names.add(clean)
            changed = True

    if changed:
        db.commit()
    rows = db.execute(select(BrandConfig).order_by(BrandConfig.brand_name)).scalars().all()
    return [
        BrandConfigDTO(
            brand_name=r.brand_name,
            tone=r.tone,
            allowed_actions=r.allowed_actions,
            allowed_languages=r.allowed_languages,
            ops_contact_text=r.ops_contact_text,
            custom_note=r.custom_note,
        )
        for r in rows
    ]


@router.put("/{brand_name}", response_model=BrandConfigDTO)
def upsert_brand(brand_name: str, body: BrandConfigDTO, db: Session = Depends(get_db)) -> BrandConfigDTO:
    row = db.execute(
        select(BrandConfig).where(BrandConfig.brand_name == brand_name)
    ).scalar_one_or_none()
    if not row:
        row = BrandConfig(brand_name=brand_name)
        db.add(row)
    row.tone = body.tone
    row.allowed_actions = body.allowed_actions
    row.allowed_languages = body.allowed_languages
    row.ops_contact_text = body.ops_contact_text
    row.custom_note = body.custom_note
    db.commit()
    db.refresh(row)
    return BrandConfigDTO(
        brand_name=row.brand_name,
        tone=row.tone,
        allowed_actions=row.allowed_actions,
        allowed_languages=row.allowed_languages,
        ops_contact_text=row.ops_contact_text,
        custom_note=row.custom_note,
    )
