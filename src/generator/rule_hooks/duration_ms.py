"""
HOOK_ID: duration_ms
DESCRIPTION: 生成操作耗时或超时时间毫秒数 (纯数字)，例如 15, 200, 1000, 5000
"""

import random


def generate() -> str:
    """生成耗时毫秒数字符串"""
    return str(random.choice([5, 12, 50, 100, 200, 500, 1000, 2000, 5000, 10000]))
