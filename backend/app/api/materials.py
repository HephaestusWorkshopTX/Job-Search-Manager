"""Application materials library — resumes and cover letters the user
uploaded, generated, or imported, stored as editable text so past
materials can feed tailored-document generation as style references.
"""

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlmodel import Session, select

from app.db import get_session
from app.models import (
    ApplicationMaterial,
    MaterialCreate,
    MaterialKind,
    MaterialRead,
    MaterialUpdate,
    utcnow,
)
from app.services.resume import extract_resume_text

router = APIRouter(prefix="/materials", tags=["materials"])

_MAX_UPLOAD_BYTES = 10 * 1024 * 1024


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


@router.post("/upload", response_model=list[MaterialRead], status_code=201)
async def upload_materials(
    files: list[UploadFile] = File(...),
    kind: MaterialKind = Form(MaterialKind.RESUME),
    role: str | None = Form(None),
    company: str | None = Form(None),
    notes: str | None = Form(None),
    session: Session = Depends(get_session),
) -> list[ApplicationMaterial]:
    """Bulk import — pick files from local storage (e.g. the Job Search
    folder); text is extracted server-side so .docx/.pdf just work."""
    created: list[ApplicationMaterial] = []
    for upload in files:
        data = await upload.read()
        if len(data) > _MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"{upload.filename} exceeds {_MAX_UPLOAD_BYTES // (1024 * 1024)}MB",
            )
        try:
            text = extract_resume_text(upload.filename or "file", data)
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail=f"{upload.filename}: {exc}"
            ) from exc
        material = ApplicationMaterial(
            kind=kind,
            filename=upload.filename or "untitled",
            text=text,
            origin="uploaded",
            role=role,
            company=company,
            notes=notes,
        )
        session.add(material)
        created.append(material)
    session.commit()
    for material in created:
        session.refresh(material)
    return created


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
