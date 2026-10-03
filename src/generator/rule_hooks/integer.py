"""
HOOK_ID: integer
DESCRIPTION: 生成常规非负整数 (计数值、容量、条数等)，例如 1, 5, 42, 100
"""

import random


def generate() -> str:
    """生成常规计数值整数"""
    return str(random.randint(1, 1000))
