from uuid import UUID

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import delete, select
from starlette.concurrency import run_in_threadpool

from app.routers.files import AppSettings, get_owned_subject
from app.schemas import MaterialAnswer, MaterialQuestion, SearchResults, SubjectCreate, SubjectOut
from app.security import CurrentUser, DatabaseSession
from app.services.material_qa import MaterialModelUnavailable, answer_question
from app.services.retrieval import retrieve
from app.services.storage import delete_files
from studyhub_core.models import DocumentFile, Subject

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
    "/{id}/search",
    response_model_exclude_unset=True,
    operation_id="searchSubjectMaterials",
    responses={404: {"description": "Subject not found"}},
)
async def search_subject_materials(
    id: UUID,
    payload: MaterialQuestion,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> SearchResults:
    await get_owned_subject(id, db, current_user.id)
    sources, unreadable = await retrieve(db, id, payload.question)
    return SearchResults(sources=sources, unreadable_files=unreadable)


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
) -> MaterialAnswer:
    await get_owned_subject(id, db, current_user.id)
    try:
        return await answer_question(db, id, payload.question)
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
    settings: AppSettings,
) -> Response:
    # Block concurrent file inserts while collecting keys for the cascading delete.
    subject = await get_owned_subject(id, db, current_user.id, lock=True)
    keys = await db.scalars(
        select(DocumentFile.storage_key).where(DocumentFile.subject_id == subject.id)
    )
    storage_keys = keys.all()
    await db.execute(delete(Subject).where(Subject.id == subject.id))
    await db.commit()
    # Do not destroy sources if the database transaction rolls back.
    await run_in_threadpool(delete_files, settings.storage_path, storage_keys)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
