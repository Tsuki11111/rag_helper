from dotenv import load_dotenv
from langgraph.constants import END
from langgraph.graph import StateGraph

from app.clients.mongo_checkpoint_clients import get_checkpointer
from app.core.logger import logger
from app.core.usage_tracker import add_tracked_node
from app.importing.nodes.node_item_name_recognition import node_item_name_recognition
from app.importing.nodes.node_dashscope_embedding import node_dashscope_embedding
from app.importing.nodes.node_document_split import node_document_split
from app.importing.nodes.node_entry import node_entry
from app.importing.nodes.node_import_kg import node_import_kg
from app.importing.nodes.node_import_milvus import node_import_milvus
from app.importing.nodes.node_import_policy_milvus import node_import_policy_milvus
from app.importing.nodes.node_md_img import node_md_img
from app.importing.nodes.node_pdf_to_md import node_pdf_to_md
from app.importing.nodes.node_policy_chunks import node_policy_chunks
from app.importing.state import ImportGraphState

load_dotenv()

# 初始化langgraph状态图
workflow = StateGraph(ImportGraphState)
# 注册所有子节点
# 用 add_tracked_node 包一层归因：节点内的模型调用记到该节点名下，见 app/core/usage_tracker.py
add_tracked_node(workflow, "node_entry", node_entry)
add_tracked_node(workflow, "node_pdf_to_md", node_pdf_to_md)
add_tracked_node(workflow, "node_md_img", node_md_img)
add_tracked_node(workflow, "node_document_split", node_document_split)
add_tracked_node(workflow, "node_item_name_recognition", node_item_name_recognition)
add_tracked_node(workflow, "node_dashscope_embedding", node_dashscope_embedding)
add_tracked_node(workflow, "node_import_milvus", node_import_milvus)
# 图谱构建依赖 Milvus 回填的 chunk_id，所以必须排在 node_import_milvus 之后
add_tracked_node(workflow, "node_import_kg", node_import_kg)
# 平台政策是简化链路：Java 政策章节 → 向量化 → 独立政策集合，不经过切分/产品名/图谱
add_tracked_node(workflow, "node_policy_chunks", node_policy_chunks)
add_tracked_node(workflow, "node_import_policy_milvus", node_import_policy_milvus)

# 设置入口节点
workflow.set_entry_point("node_entry")
# 定义条件边的路由函数
def route_after_entry(state: ImportGraphState) -> str:
    """
    知识库路由：
    - policy -> node_policy_chunks（仅 Markdown，简化链路）
    - product + pdf -> node_pdf_to_md
    - product + md -> node_md_img
    - 其他 -> END
    :param state:
    :return:
    """
    if state.get("knowledge_base") == "policy":
        return "node_policy_chunks"
    if state["is_pdf_read_enabled"]:
        return "node_pdf_to_md"
    elif state["is_md_read_enabled"]:
        return "node_md_img"
    else:
        return END

workflow.add_conditional_edges(
    "node_entry",
    route_after_entry,
    path_map={
        "node_policy_chunks": "node_policy_chunks",
        "node_pdf_to_md": "node_pdf_to_md",
        "node_md_img": "node_md_img",
        END: END,
    }
)
# 定义静态边
# PDF 路径也要经过 node_md_img：MinerU 产出的是本地相对路径 ![](images/xxx.jpg)，
# 需要由 node_md_img 上传到 MinIO 并用视觉模型生成图片描述，才能让检索拿到可访问的图片URL
workflow.add_edge("node_pdf_to_md", "node_md_img")
workflow.add_edge("node_md_img", "node_document_split")
workflow.add_edge("node_document_split", "node_item_name_recognition")
workflow.add_edge("node_item_name_recognition", "node_dashscope_embedding")
# 向量化后按知识库分流：产品文档回填 kb_chunks 并抽图谱，政策写独立集合
def route_after_embedding(state: ImportGraphState) -> str:
    return "node_import_policy_milvus" if state.get("knowledge_base") == "policy" else "node_import_milvus"

workflow.add_conditional_edges(
    "node_dashscope_embedding",
    route_after_embedding,
    path_map={
        "node_import_milvus": "node_import_milvus",
        "node_import_policy_milvus": "node_import_policy_milvus",
    }
)
workflow.add_edge("node_import_milvus", "node_import_kg")
workflow.add_edge("node_import_kg", END)
# 政策链路：章节 -> 复用向量化 -> 独立政策集合
workflow.add_edge("node_policy_chunks", "node_dashscope_embedding")
workflow.add_edge("node_import_policy_milvus", END)
# 编译节点
# **惰性编译**（与查询侧同款）：checkpointer 是编译时绑定的，而 Mongo 不可用时会降级成
# 内存 saver，等它恢复了得换回真 saver —— 所以按 kind 判断要不要重编译（重编译很便宜）
_import_app = None
_import_app_kind = None


def import_thread_id(task_id: str) -> str:
    """
    导入图的 thread_id 约定

    前缀 `import_` 是刻意的：服务启动扫描「没跑完的导入」时靠它把导入线程与查询线程分开
    （查询侧的 thread_id 是纯 hex 的 run_id，不会撞）。**别在别处另写一份**，都调这个。
    """
    return f"import_{task_id}"


def get_import_app():
    """
    取编译好的导入图（惰性，带检查点存储）

    接上检查点后，**每次 `stream` / `invoke` 都必须带 `thread_id`**
    （`graph_config(import_thread_id(task_id))`），否则 LangGraph 直接报错。
    """
    global _import_app, _import_app_kind
    saver, kind = get_checkpointer()
    if _import_app is None or kind != _import_app_kind:
        _import_app = workflow.compile(checkpointer=saver)
        _import_app_kind = kind
        logger.info(f"[import main_graph] 导入图已编译，检查点存储={kind}")
    return _import_app
