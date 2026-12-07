"""
HOOK_ID: duration_ms
DESCRIPTION: Duration or timeout in milliseconds, expressed as digits, e.g. 15, 200 or 5000.
"""

import random


def generate() -> str:
    """生成耗时毫秒数字符串"""
    return str(random.choice([5, 12, 50, 100, 200, 500, 1000, 2000, 5000, 10000]))
