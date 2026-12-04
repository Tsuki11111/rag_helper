import json
import queue
import asyncio
from typing import Dict, Any, Optional, AsyncGenerator
from fastapi import Request

from app.core.logger import logger


class SSEEvent:
    READY = "ready"         # 连接建立
    PROGRESS = "progress"   # 任务节点进度
    DELTA = "delta"         # LLM 流式输出增量
    USAGE = "usage"         # 本次请求的用量累计（每记完一笔推一次，供前端实时显示消耗）
    PAUSED = "paused"       # 本轮被用户主动暂停（生成作废，payload 含真实进度）
    CONFIRM = "confirm"     # 图主动中断、在等用户确认产品（payload 含卡片内容与选项）
    TRACE = "trace"         # 统一执行流：主 agent 的调度步骤（派发/工具返回，M5 渲染灰字）
    FINAL = "final"         # 最终完整答案
    ERROR = "error"         # 错误信息
    CLOSE = "__close__"     # 关闭连接信号


# 全局 SSE 会话队列存储
# Key: session_id, Value: queue.Queue
_session_stream: Dict[str, queue.Queue] = {}

# 生成器等待队列就绪的最长时长（秒）与轮询间隔
# 用于兼容「前端先订阅、后提交问题」的调用顺序
QUEUE_WAIT_TIMEOUT = 15.0
QUEUE_POLL_INTERVAL = 0.2

def get_sse_queue(session_id: str) -> Optional["queue.Queue"]:
    """获取指定 session 的队列"""
    return _session_stream.get(session_id)

def create_sse_queue(session_id: str) -> "queue.Queue":
    """创建并注册一个新的 SSE 队列"""
    logger.debug(f"[SSE] 创建队列，session={session_id}")
    q = queue.Queue()
    _session_stream[session_id] = q
    return q

def remove_sse_queue(session_id: str, queue_obj: Optional["queue.Queue"] = None) -> None:
    """
    移除指定 session 的队列

    :param queue_obj: 传了就**只在当前登记的还是它时**才删。挂起/恢复这类
        「同一个 session 先后两次订阅」的时序下，旧生成器晚到的 finally 会把
        新订阅的队列删掉，恢复后的事件就全丢了
    """
    if queue_obj is not None and _session_stream.get(session_id) is not queue_obj:
        logger.debug(f"[SSE] 跳过移除队列，session={session_id}（已被新订阅替换）")
        return
    logger.debug(f"[SSE] 移除队列，session={session_id}")
    _session_stream.pop(session_id, None)

def _sse_pack(event: str, data: Dict[str, Any]) -> str:
    """打包 SSE 消息格式"""
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"

def push_to_session(session_id: str, event: str, data: Dict[str, Any]) -> None:
    """
    通过 session_id 推送事件
    """
    stream_queue = get_sse_queue(session_id)
    if stream_queue:
        stream_queue.put({"event": event, "data": data})
    else:
        # gRPC 生产链路不走 SSE 队列，这里是常态，用 debug 而不是 warning
        logger.debug(f"[SSE] 没有队列可推送，session={session_id}，event={event}")

async def sse_generator(session_id: str, request: Request):
    """
    SSE 生成器，用于 FastAPI 的 StreamingResponse
    """
    logger.debug(f"[SSE] 生成器启动，session={session_id}")

    # 等待队列就绪：前端可能「先订阅再提交问题」，此时 /query 尚未创建队列。
    # 若此处直接返回，连接会立即断开、后续事件无人消费（实测会导致收不到任何事件）。
    # 因此轮询等待队列出现，最多等 QUEUE_WAIT_TIMEOUT 秒。
    waited = 0.0
    stream_queue = get_sse_queue(session_id)
    while stream_queue is None and waited < QUEUE_WAIT_TIMEOUT:
        if await request.is_disconnected():
            logger.info(f"[SSE] 等待队列期间客户端已断开，session={session_id}")
            return
        await asyncio.sleep(QUEUE_POLL_INTERVAL)
        waited += QUEUE_POLL_INTERVAL
        stream_queue = get_sse_queue(session_id)

    if stream_queue is None:
        logger.error(
            f"[SSE] 等待 {waited:.1f}s 后仍没有队列，session={session_id}，"
            f"当前已登记：{list(_session_stream.keys())}")
        return
    logger.info(f"[SSE] 队列就绪，session={session_id}（等待 {waited:.1f}s）")

    loop = asyncio.get_running_loop()
    try:
        # 发送连接建立信号
        logger.debug(f"[SSE] 发送 ready 信号，session={session_id}")
        yield _sse_pack("ready", {})

        while True:
            # 若客户端断开，尽快退出
            if await request.is_disconnected():
                logger.info(f"[SSE] 客户端已断开，session={session_id}")
                break

            try:
                # 使用 run_in_executor 避免阻塞 async 事件循环
                msg = await loop.run_in_executor(None, stream_queue.get, True, 1.0)
            except queue.Empty:
                continue

            event = msg.get("event")
            data = msg.get("data")

            # 特殊关闭事件
            if event == "__close__":
                logger.debug(f"[SSE] 收到关闭信号，session={session_id}")
                break

            yield _sse_pack(event, data)
    except (asyncio.CancelledError, ConnectionResetError, BrokenPipeError):
        logger.info(f"[SSE] 客户端已断开（取消/重置/管道），session={session_id}")
        # 生成器被取消/对端断开：静默退出
        return
    except Exception:
        # 只有这一处会丢掉整轮 SSE，必须留堆栈
        logger.exception(f"[SSE] 生成器异常，session={session_id}")
    finally:
        logger.debug(f"[SSE] 生成器结束，session={session_id}")
        # 清理资源：只删自己那一个 —— 挂起/恢复时本生成器可能已被新订阅替换
        remove_sse_queue(session_id, stream_queue)