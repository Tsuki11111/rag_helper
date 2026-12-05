"""会话历史的读写策略（IO 在 `app/clients/mongo_history_clients`）。"""
from langchain_core.messages import AIMessage, HumanMessage

from app.clients.mongo_history_clients import get_recent_messages, save_chat_message
from app.core.logger import logger

NODE_NAME = "memory.session"


def build_messages(session_id: str, user_id: str, message: str) -> list:
    """读历史组装上下文（读失败自然退化成本轮独立）。"""
    messages = []
    for m in get_recent_messages(session_id, user_id=user_id):
        text = (m.get("text") or "").strip()
        if not text:
            continue
        messages.append(HumanMessage(content=text) if m.get("role") == "user"
                        else AIMessage(content=text))
    messages.append(HumanMessage(content=message))
    return messages


def safe_save(session_id: str, role: str, text: str, images: list = None,
              products: list = None, trace: list = None, forms: list = None,
              form_result_for: str = "",
              user_id: str = None, tenant_id: str = None) -> None:
    """写会话历史 —— 写不进去是历史的事，绝不能连带弄挂这一轮（与记账同一条规矩）。"""
    try:
        save_chat_message(session_id, role, text, images=images, products=products,
                          trace=trace, forms=forms, form_result_for=form_result_for,
                          user_id=user_id, tenant_id=tenant_id)
    except Exception as e:
        logger.warning(f"[{NODE_NAME}] 会话历史写入失败（不影响本轮）：{e}")
