"""跨轮记忆策略层。

只放「怎么读写对话状态」；具体 IO 仍在 `app/clients`（Mongo / Redis）。
本轮内、进程内的临时状态在 `app/agent/context/`。
"""
