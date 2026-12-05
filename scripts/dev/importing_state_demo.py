"""手工联调脚本：原 app/importing/state.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.importing.state as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})

# 生产模块已不保留该导入（D46），脚本自行声明
from app.core.logger import logger


"""
测试
"""
# 创建默认状态
state = create_default_state(local_file_path="万用表RS-12的使用.pdf")
logger.info(state)
