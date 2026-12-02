"""douyin_dl —— F 板块：抖音下载功能（可插拔多源架构）。

与 B 板块完全解耦：只调用 douyin_service 公开函数（b_contract 源），
其余源（yt_dlp / third_party_api）独立实现。零外网直连抖音，测试可完全离线。
"""
__version__ = "0.1.0"
