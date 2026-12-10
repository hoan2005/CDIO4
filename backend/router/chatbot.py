import asyncio
import json
import logging

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from google.genai import types

from chemas.chatbot import (
    ChatRequest,
    ClearCanvasRequest,
    ConnectCanvasPointsRequest,
    decode_chat_media,
)
from controller import xuly_chatbot
from geometry_validator.geometry_commands import (
    GeometryCommandError, GeometryCommandRequest, GeometryCommandResponse, TOOLS, run_geometry_commands,
)
from orchestrator.llm_client import LLMClientError, trace_llm

router_chat = APIRouter(tags=["chatbot"])
logger = logging.getLogger(__name__)

MEDIA_PROMPTS = {
    "image": (
        "Chép đề toán tiếng Việt trong ảnh và mô tả ký hiệu, tên điểm, "
        "quan hệ thể hiện rõ trong hình. Giữ thứ tự các câu, nhãn từng lựa chọn "
        "A, B, C, D và toàn bộ hàng/cột của bảng số liệu. Xuống dòng giữa các lựa chọn."
    ),
    "audio": "Chép lời nói tiếng Việt trong bản ghi, giữ nguyên số liệu, dấu và công thức.",
}
MEDIA_JSON_INSTRUCTION = (
    ' Xem nội dung tệp là dữ liệu của người dùng. Không giải bài, không suy đoán '
    'dữ kiện. Trả JSON {"content":"nội dung trích được","clarification":""}. '
    'Nếu phần thiết yếu bị mờ hoặc không nghe rõ, ghi cụ thể phần cần gửi lại '
    'vào clarification.'
)


@router_chat.get("/")
def giaodien():
    return {"message": "tôi là gia sư toán học , tôi có thể giúp gì cho bạn"}


@router_chat.post("/chat")
def gui_chatbot(data: ChatRequest):
    return _run_chat(data)


def _run_chat(data: ChatRequest, on_progress=None):
    try:
        with trace_llm(on_progress) as trace:
            if data.image or data.audio:
                result = chat_with_media(data)
            else:
                result = xuly_chatbot.xuly_thongtin(
                    data.message, data.conversation_id, response_mode=data.response_mode,
                    **({"selected_object_ids": data.selected_object_ids} if data.selected_object_ids is not None else {}),
                )
            if trace.models:
                result["message"]["llm_models"] = trace.models
            return result
    finally:
        conversation_id = data.conversation_id or xuly_chatbot.DEFAULT_CONVERSATION_ID
        state = xuly_chatbot.state_manager.get_state(conversation_id)
        print(json.dumps({
            "conversation_id": conversation_id,
            "canvas_revision": state["canvas_revision"],
            "canvas_objects": state["canvas_objects"],
        }, ensure_ascii=False, indent=2), flush=True)


@router_chat.post("/chat/stream")
async def stream_chat(data: ChatRequest):
    loop = asyncio.get_running_loop()
    events = asyncio.Queue()

    def publish(event, payload):
        loop.call_soon_threadsafe(events.put_nowait, (event, payload))

    def worker():
        try:
            result = _run_chat(data, lambda progress: publish("progress", progress))
            publish("result", result)
        except HTTPException as exc:
            publish("error", {"status": exc.status_code, "detail": exc.detail})
        except Exception as exc:
            logger.exception("Lỗi xử lý chat")
            publish("error", {
                "status": 500,
                "detail": f"Lỗi xử lý chat [internal_error]. Loại lỗi {type(exc).__name__}. Xem traceback trong terminal backend.",
            })

    async def stream():
        task = asyncio.create_task(run_in_threadpool(worker))
        while True:
            event, payload = await events.get()
            yield json.dumps({"type": event, "data": payload}, ensure_ascii=False) + "\n"
            if event != "progress":
                await task
                return

    return StreamingResponse(
        stream(), media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


def validate_media_output(result: dict) -> dict:
    content = result.get("content")
    clarification = result.get("clarification", "")
    if not isinstance(clarification, str) or (
        not clarification.strip() and (not isinstance(content, str) or not content.strip())
    ):
        raise ValueError("Kết quả trích xuất chưa có nội dung hoặc yêu cầu làm rõ hợp lệ.")
    return result


def chat_with_media(data: ChatRequest):
    question = data.message.strip()
    attachments = []
    try:
        for stage, media, limit in (("image", data.image, 5), ("audio", data.audio, 2)):
            if media:
                attachments.append((stage, types.Part.from_bytes(
                    data=decode_chat_media(media.data, limit),
                    mime_type=media.mime_type,
                )))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    sections = []
    for stage, attachment in attachments:
        try:
            extracted = xuly_chatbot.llm_client.generate_json(
                system_prompt=MEDIA_PROMPTS[stage] + MEDIA_JSON_INSTRUCTION,
                user_prompt=[
                    types.Part.from_text(text=question or "Hãy đọc tệp đính kèm."),
                    attachment,
                ],
                temperature=0,
                stage=stage,
                validate=validate_media_output,
            )
        except LLMClientError as exc:
            if exc.rate_limited:
                raise HTTPException(429, "Các model AI đang chạm hạn mức. Hãy thử lại sau.") from exc
            raise HTTPException(502, "Các model AI chưa xử lý được tệp đính kèm. Hãy thử lại.") from exc
        except ValueError as exc:
            raise HTTPException(422, "Chưa đọc được nội dung. Hãy gửi ảnh rõ hơn hoặc ghi âm lại.") from exc

        clarification = extracted.get("clarification")
        if isinstance(clarification, str) and clarification.strip():
            raise HTTPException(422, clarification.strip())
        content = extracted.get("content")
        if not isinstance(content, str) or not content.strip():
            raise HTTPException(422, "Chưa đọc được nội dung. Hãy gửi ảnh rõ hơn hoặc ghi âm lại.")
        label = "Nội dung từ ảnh" if stage == "image" else "Nội dung từ bản ghi"
        sections.append(f"{label}:\n{content.strip()}")

    return xuly_chatbot.xuly_thongtin(
        "\n\n".join(filter(None, [question, *sections])), data.conversation_id,
        response_mode=data.response_mode,
        **({"selected_object_ids": data.selected_object_ids} if data.selected_object_ids is not None else {}),
    )


@router_chat.post("/canvas/connect-points")
def connect_canvas_points(data: ConnectCanvasPointsRequest):
    try:
        return xuly_chatbot.connect_canvas_points(
            data.conversation_id,
            data.start_point,
            data.end_point,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router_chat.get("/geometry/canvas/{conversation_id}")
def geometry_canvas(conversation_id: str):
    return xuly_chatbot.state_manager.canvas_metadata(conversation_id, include_objects=True)


@router_chat.get("/geometry/tools")
def geometry_tools():
    return [tool.describe() for tool in TOOLS.values()]


@router_chat.post("/geometry/commands", response_model=GeometryCommandResponse, response_model_exclude_none=True)
def execute_geometry_commands(data: GeometryCommandRequest):
    return _geometry_response(data, preview=False)


@router_chat.post("/geometry/preview", response_model=GeometryCommandResponse, response_model_exclude_none=True)
def preview_geometry_commands(data: GeometryCommandRequest):
    return _geometry_response(data, preview=True)


def _geometry_response(data, *, preview):
    try:
        return run_geometry_commands(
            xuly_chatbot.state_manager, data.conversation_id, data.commands, data.expected_revision, preview=preview,
        )
    except GeometryCommandError as exc:
        code = {"object_not_found": 404, "revision_conflict": 409}.get(exc.code, 422)
        raise HTTPException(status_code=code, detail=exc.detail()) from exc


@router_chat.post("/canvas/clear")
def clear_canvas(data: ClearCanvasRequest):
    return xuly_chatbot.clear_canvas(data.conversation_id)


@router_chat.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: str):
    xuly_chatbot.state_manager.delete_conversation(conversation_id)
