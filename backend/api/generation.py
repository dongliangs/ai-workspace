from fastapi import APIRouter, Depends, HTTPException, Query, status

from api.sse import GenerationReplayResponse
from core.security import get_current_user
from models.user import User
from schemas.common import ApiResponse
from schemas.generation import GenerationCancelResponse, GenerationStatusResponse
from services.generation_manager import GenerationHandle, cancel_generation, get_generation

router = APIRouter(
    prefix="/generations",
    tags=["generation"],
)


def _status_response(handle: GenerationHandle) -> GenerationStatusResponse:
    return GenerationStatusResponse(
        generation_id=handle.generation_id,
        conversation_id=handle.conversation_id,
        status=handle.status,
        content="".join(handle.content_parts),
        message_id=handle.message_id,
        event_count=len(handle.events),
        cancel_reason=handle.cancel_reason,
        resumable=handle.source_started or not handle.source_finished,
        created_at=handle.created_at,
        updated_at=handle.updated_at,
    )


@router.get(
    "/{generation_id}",
    response_model=ApiResponse[GenerationStatusResponse],
)
async def get_generation_request(
    generation_id: str,
    current_user: User = Depends(get_current_user),
):
    """查询当前用户的生成状态、已生成正文和事件数量。"""
    handle = get_generation(generation_id, current_user.id)
    if handle is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="生成任务不存在或已过期",
        )
    return ApiResponse(code=0, data=_status_response(handle), message="ok")


@router.post("/{generation_id}/resume")
async def resume_generation_request(
    generation_id: str,
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
):
    """回放指定序号之后的事件，并继续等待后续增量。"""
    handle = get_generation(generation_id, current_user.id)
    if handle is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="生成任务不存在或已过期",
        )
    if not handle.source_started and not handle.source_finished:
        # 正常请求一定已经在响应开始时启动 pump；该分支用于保护异常调用。
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="生成任务尚未开始",
        )
    return GenerationReplayResponse(handle, offset=offset)


@router.post(
    "/{generation_id}/cancel",
    response_model=ApiResponse[GenerationCancelResponse],
)
async def cancel_generation_request(
    generation_id: str,
    current_user: User = Depends(get_current_user),
):
    """请求停止当前用户正在执行的生成任务。"""
    handle = cancel_generation(generation_id, current_user.id)
    if handle is None:
        # 不区分“任务不存在”和“无权访问”，避免泄露其他用户的生成 ID。
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="生成任务不存在或已经结束",
        )

    return ApiResponse(
        code=0,
        data=GenerationCancelResponse(
            generation_id=handle.generation_id,
            conversation_id=handle.conversation_id,
        ),
        message="已发送停止生成请求",
    )
