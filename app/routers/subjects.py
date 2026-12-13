from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select

from app.config import Settings, get_settings
from app.models import Subject
from app.routers.files import get_owned_subject
from app.schemas import MaterialAnswer, MaterialQuestion, SubjectCreate, SubjectOut
from app.security import CurrentUser, DatabaseSession
from app.services.material_qa import MaterialModelUnavailable, answer_question

router = APIRouter(prefix="/api/subjects", tags=["Subjects"])


@router.get("", response_model=list[SubjectOut], operation_id="listSubjects")
async def list_subjects(db: DatabaseSession, current_user: CurrentUser) -> list[Subject]:
    subjects = await db.scalars(
        select(Subject)
        .where(Subject.user_id == current_user.id)
        .order_by(Subject.created_at, Subject.id)
    )
    return list(subjects)


@router.post(
    "", response_model=SubjectOut, status_code=status.HTTP_201_CREATED, operation_id="createSubject"
)
async def create_subject(
    payload: SubjectCreate,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> Subject:
    subject = Subject(user_id=current_user.id, name=payload.name)
    db.add(subject)
    await db.commit()
    return subject


@router.post(
    "/{id}/questions",
    response_model=MaterialAnswer,
    response_model_exclude_unset=True,
    operation_id="askSubjectMaterials",
    responses={
        404: {"description": "Subject not found"},
        503: {"description": "Chat model unavailable"},
    },
)
async def ask_subject_materials(
    id: UUID,
    payload: MaterialQuestion,
    db: DatabaseSession,
    current_user: CurrentUser,
    settings: Annotated[Settings, Depends(get_settings)],
) -> MaterialAnswer:
    await get_owned_subject(id, db, current_user.id)
    try:
        return await answer_question(db, id, settings.storage_path, payload.question)
    except MaterialModelUnavailable as error:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Chat model unavailable"
        ) from error


@router.delete(
    "/{id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteSubject",
    responses={status.HTTP_404_NOT_FOUND: {"description": "Subject not found"}},
)
async def delete_subject(
    id: UUID,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> Response:
    subject = await get_owned_subject(id, db, current_user.id)
    await db.delete(subject)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
