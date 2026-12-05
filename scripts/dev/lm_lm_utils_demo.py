"""手工联调脚本：原 app/lm/lm_utils.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.lm.lm_utils as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


logger.info("===== 开始执行LLM客户端工具测试 =====")
try:
    # 测试1：默认配置（默认模型+普通模式）
    client1 = get_llm_client()
    logger.info("✅ 测试1通过：默认配置客户端创建成功")

    # 测试2：指定多模态模型（qwen-vl-plus）+ 普通模式
    client2 = get_llm_client(model="qwen-vl-plus")
    logger.info("✅ 测试2通过：指定多模态模型客户端创建成功")

    # 测试3：同一模型+模式，验证缓存命中
    client3 = get_llm_client(model="qwen-vl-plus")
    logger.info(f"✅ 测试3通过：缓存机制验证成功，client2与client3为同一实例：{client2 is client3}")

    # 测试4：开启JSON输出模式
    client4 = get_llm_client(model="qwen-plus", json_mode=True)
    logger.info("✅ 测试4通过：JSON输出模式客户端创建成功")

except Exception as e:
    logger.error(f"❌ LLM客户端工具测试失败：{str(e)}", exc_info=True)
finally:
    logger.info("===== LLM客户端工具测试结束 =====")
