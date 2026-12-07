"""
HOOK_ID: boolean
DESCRIPTION: Lowercase boolean: true or false.
"""

import random


def generate() -> str:
    """生成布尔值字符串"""
    return random.choice(["true", "false"])
