"""
HOOK_ID: boolean
DESCRIPTION: 生成小写布尔值 true 或 false
"""

import random


def generate() -> str:
    """生成布尔值字符串"""
    return random.choice(["true", "false"])
