"""Application materials library — resumes and cover letters the user
uploaded, generated, or imported, stored as editable text so past
materials can feed tailored-document generation as style references.
"""

import re

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlmodel import Session, select

from app.db import get_session
from app.models import (
    ApplicationMaterial,
    MaterialCreate,
    MaterialKind,
    MaterialRead,
    MaterialUpdate,
    MaterialUploadResult,
    utcnow,
)
from app.services.resume import extract_resume_text

router = APIRouter(prefix="/materials", tags=["materials"])

_MAX_UPLOAD_BYTES = 10 * 1024 * 1024

_RESUME_NAME_TOKENS = ("resume", "cv", "curriculum", "vitae")
_SALUTATION_RE = re.compile(
    r"^(?:dear\b|to whom it may concern\b|hello\s+.+team\b)", re.IGNORECASE
)
_CLOSING_RE = re.compile(
    r"^(?:sincerely|all the best|best regards|warm regards|respectfully|kind regards)[,.!]?$",
    re.IGNORECASE,
)


def _detect_material_kind(filename: str, text: str) -> MaterialKind:
    """Classify an uploaded document: filename keywords first, then a
    content sniff across the opening/closing lines — cover letters carry
    a 'Dear …' salutation (even below a letterhead) or standard closing."""
    name = filename.lower()
    if "cover" in name:
        return MaterialKind.COVER_LETTER
    if any(token in name for token in _RESUME_NAME_TOKENS):
        return MaterialKind.RESUME
    non_empty = [l.strip() for l in text.splitlines() if l.strip()]
    if any(_SALUTATION_RE.match(line) for line in non_empty[:15]):
        return MaterialKind.COVER_LETTER
    if any(_CLOSING_RE.match(line) for line in non_empty[-6:]):
        return MaterialKind.COVER_LETTER
    return MaterialKind.RESUME


@router.get("", response_model=list[MaterialRead])
def list_materials(
    kind: MaterialKind | None = None,
    q: str | None = None,
    session: Session = Depends(get_session),
) -> list[ApplicationMaterial]:
    statement = select(ApplicationMaterial).order_by(
        ApplicationMaterial.created_at.desc()
    )
    if kind is not None:
        statement = statement.where(ApplicationMaterial.kind == kind)
    if q:
        like = f"%{q}%"
        statement = statement.where(
            ApplicationMaterial.filename.ilike(like)
            | ApplicationMaterial.company.ilike(like)
            | ApplicationMaterial.role.ilike(like)
        )
    return list(session.exec(statement).all())


@router.post("", response_model=MaterialRead, status_code=201)
def create_material(
    payload: MaterialCreate, session: Session = Depends(get_session)
) -> ApplicationMaterial:
    material = ApplicationMaterial(**payload.model_dump())
    session.add(material)
    session.commit()
    session.refresh(material)
    return material


@router.post("/upload", response_model=MaterialUploadResult, status_code=201)
async def upload_materials(
    files: list[UploadFile] = File(...),
    kind: str = Form("resume"),
    role: str | None = Form(None),
    company: str | None = Form(None),
    notes: str | None = Form(None),
    session: Session = Depends(get_session),
) -> MaterialUploadResult:
    """Bulk import — pick files from local storage (e.g. the Job Search
    folder); text is extracted server-side so .docx/.pdf just work.
    Per-file failures are collected into `errors` so one bad file can't
    sink the rest of the batch; a batch where nothing imports still 422s.
    `kind="auto"` classifies each file from its filename/content.
    """
    if kind != "auto":
        try:
            MaterialKind(kind)
        except ValueError:
            raise HTTPException(
                status_code=422,
                detail="kind must be 'resume', 'cover_letter', or 'auto'",
            ) from None
    created: list[ApplicationMaterial] = []
    errors: list[str] = []
    for upload in files:
        data = await upload.read()
        filename = upload.filename or "file"
        if len(data) > _MAX_UPLOAD_BYTES:
            errors.append(
                f"{filename} exceeds {_MAX_UPLOAD_BYTES // (1024 * 1024)}MB"
            )
            continue
        try:
            text = extract_resume_text(filename, data)
        except ValueError as exc:
            errors.append(f"{filename}: {exc}")
            continue
        material = ApplicationMaterial(
            kind=(
                _detect_material_kind(filename, text)
                if kind == "auto"
                else MaterialKind(kind)
            ),
            filename=filename,
            text=text,
            origin="uploaded",
            role=role,
            company=company,
            notes=notes,
        )
        session.add(material)
        created.append(material)
    if not created:
        raise HTTPException(status_code=422, detail="; ".join(errors))
    session.commit()
    for material in created:
        session.refresh(material)
    return MaterialUploadResult(materials=created, errors=errors)


@router.get("/{material_id}", response_model=MaterialRead)
def get_material(
    material_id: int, session: Session = Depends(get_session)
) -> ApplicationMaterial:
    material = session.get(ApplicationMaterial, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail="Material not found")
    return material


@router.put("/{material_id}", response_model=MaterialRead)
def update_material(
    material_id: int,
    payload: MaterialUpdate,
    session: Session = Depends(get_session),
) -> ApplicationMaterial:
    material = session.get(ApplicationMaterial, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail="Material not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(material, field, value)
    material.updated_at = utcnow()
    session.add(material)
    session.commit()
    session.refresh(material)
    return material


@router.delete("/{material_id}", status_code=204)
def delete_material(
    material_id: int, session: Session = Depends(get_session)
) -> None:
    material = session.get(ApplicationMaterial, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail="Material not found")
    session.delete(material)
    session.commit()
