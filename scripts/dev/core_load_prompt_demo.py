"""手工联调脚本：原 app/core/load_prompt.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.core.load_prompt as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


root_folder = "hl3070使用说明书"  # 要替换的文件名称
image_content = ("这是图片的上文内容", "这是图片的下文内容")  # 要替换的上下文
# 调用时传入所有需要渲染的变量（键名必须和.prompt中的占位符完全一致）
final_prompt = load_prompt(
    name='image_summary',
    root_folder=root_folder,  # 对应{root_folder}
    image_content=image_content  # 对应{image_content[0]}、{image_content[1]}
)
print("✅ 渲染后的最终提示词：")
print(final_prompt)
