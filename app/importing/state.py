from typing import Dict, List, TypedDict, Union
import copy
from app.core.logger import logger

class Chunk(TypedDict, total=False):
    """节点间流转的切片形状（用作 Milvus payload 的字段不要改名）。

    total=False：不同阶段只填自己负责的字段——切分节点产出切分字段，
    产品名节点补 item_name，向量节点补向量，Milvus 节点补稳定键，
    政策链路另带政策字段。

    注意：这是**节点之间的字段全集**，不等于 Milvus payload。`kb_chunks` 只取
    12 个字段（`part` 不入库，写入时映射为 `section_index`；`heading_path`、
    `embedding_text` 与政策字段也不进 kb_chunks，见 `node_import_milvus.step_4`）。
    """

    # --- 切分（node_document_split 产出）---
    title: str              # 切片标题；长段落二次切分后为「原标题_序号」
    content: str            # 切片正文
    file_title: str         # 所属文档标题（文件名去后缀）
    parent_title: str       # 父章节标题；短切片合并与 chunk_key 分组都用它
    part: int               # 章节内序号，从 1 开始；合并后沿用前一段的序号
    heading_path: str       # 真实 Markdown 标题层级路径，如「# 手册 > ## 3 安装」；可为空

    # --- 产品名（node_item_name_recognition 回填）---
    item_name: str          # 大模型识别出的产品主体名称，向量化时会前置进嵌入文本

    # --- 向量（node_dashscope_embedding 回填）---
    embedding_text: str               # 上游给定的完整嵌入文本（政策链路），有值时不再拼接
    dense_vector: List[float]         # 稠密向量
    sparse_vector: Dict[int, float]   # 稀疏向量 {token_id: weight}

    # --- 稳定键（node_import_milvus 经 build_chunk_fields 回填）---
    chunk_key: str            # 稳定主键：文档 + 章节 + 章节内序号
    chunk_id: Union[int, str] # Milvus upsert 时是 int，之后回填为字符串便于 JSON 序列化
    section_path: str         # 章节路径，优先 heading_path，否则「parent_title > title」
    section_index: int        # 章节序号，即 part
    chunk_index: int          # 同一章节内的切片序号，从 0 开始

    # --- 政策（node_policy_chunks 产出，仅 policy 链路）---
    policy_key: str         # 政策短标识，如 refund
    policy_title: str       # 政策标题
    section_no: int         # Java 侧章节序号
    heading: str            # 章节标题
    version: str            # 政策版本


class ImportGraphState(TypedDict):
    """
    图的状态定义，包含所有节点产生和消费的数据字段。
    TypedDict 让我们在代码中能有自动补全和类型检查。
    使用字典式访问（如state["session_id"]、state.get("embedding_chunks")）
    """
    task_id: str          # 任务唯一ID，用于追踪日志

    # --- 知识库路由 ---
    # product=产品文档（PDF/MD 全链路）；policy=平台政策（仅 MD，走政策简化链路）
    knowledge_base: str
    policy_key: str       # 政策短标识，如 terms/privacy/refund/merchant

    # --- 流程控制标记 ---
    is_md_read_enabled: bool   # 是否启用 Markdown 读取路径
    is_pdf_read_enabled: bool  # 是否启用 PDF 读取路径


    # --- 切块相关 ---
    is_normal_split_enabled: bool
    is_silicon_flow_api_enabled: bool
    is_advanced_split_enabled: bool
    is_vllm_enabled: bool

    # --- 路径相关 ---
    local_dir: str        # 当前工作目录或输出目录
    local_file_path: str  # 原始输入文件路径
    file_title: str       # 文件标题（文件名去后缀）
    pdf_path: str         # PDF 文件路径 (如果输入是PDF)
    md_path: str          # Markdown 文件路径 (转换后或直接输入的)
    split_path: str       # 分块后的文件路径
    embeddings_path: str  # 向量数据库文件路径

    # --- 内容数据 ---
    md_content: str       # Markdown 的全文内容
    chunks: List[Chunk]   # 切片列表；各阶段只填自己那部分字段，形状见 Chunk
    item_name: str        # 识别出的主体名称 (如: "万用表")，用于增强检索

    # --- 数据库相关 ---
    item_name_embedding: list # item_name 的稠密向量，供 Milvus 产品名称集合使用
    item_name_saved: bool     # item_name 是否已成功写入 Milvus

    # --- 续跑相关 ---
    # 这两个由服务在上传时写进来，**必须在这里声明**，否则会被 LangGraph 静默丢弃（HANDOFF §4.4）。
    # 用途：服务重启后靠检查点续跑，得从 state 里读回它们才能收尾（回填去重记录、记账归因）
    file_hash: str            # 文件 SHA-256，续跑时回填去重记录要用
    tenant_id: str            # 上传者租户，续跑那一段的记账归因


# 建议定一个初始化对象，方便后续使用
# 定义图状态的默认初始值
graph_default_state: ImportGraphState = {
    "task_id":"",
    "knowledge_base": "product",
    "policy_key": "",
    "is_pdf_read_enabled": False,
    "is_md_read_enabled": False,
    "is_normal_split_enabled": True,
    "is_silicon_flow_api_enabled": True,
    "is_advanced_split_enabled": False,
    "is_vllm_enabled": False,
    "local_dir": "",
    "local_file_path": "",
    "pdf_path": "",
    "md_path": "",
    "file_title": "",
    "split_path": "",
    "embeddings_path": "",
    "md_content": "",
    "chunks": [],
    "item_name": "",
    "item_name_embedding": [],
    "item_name_saved": False,
    "file_hash": "",
    "tenant_id": ""
}

def create_default_state(**overrides) -> ImportGraphState:
    """
    创建默认状态，支持覆盖

    Args:
        **overrides: 要覆盖的字段（关键字参数解包）

    Returns:
        新的状态实例

    Examples:
        state = create_default_state(task_id="task_001", local_file_path="doc.pdf")
    """

    # 默认状态
    state = copy.deepcopy(graph_default_state)
    # 用 overrides 覆盖默认值
    state.update(overrides)
    # 返回创建好的状态字典实例
    return state

def get_default_state() -> ImportGraphState:
    """
    返回一个新的状态实例，避免全局变量污染
    """
    return copy.deepcopy(graph_default_state)


if __name__ == "__main__":
    """
    测试
    """
    # 创建默认状态
    state = create_default_state(local_file_path="万用表RS-12的使用.pdf")
    logger.info(state)