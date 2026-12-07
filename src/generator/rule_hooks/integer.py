"""
HOOK_ID: integer
DESCRIPTION: Nonnegative integer for a count or capacity, e.g. 1, 5, 42 or 100.
"""

import random


def generate() -> str:
    """生成常规计数值整数"""
    return str(random.randint(1, 1000))
