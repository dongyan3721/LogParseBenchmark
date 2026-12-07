"""
HOOK_ID: session_id
DESCRIPTION: 64-bit hexadecimal session ID, e.g. 0x1000000000000a.
"""

import random


def generate() -> str:
    """生成十六进制分布式会话标识"""
    prefix = random.randint(1, 9)
    suffix = random.randint(0x1000000000000, 0xFFFFFFFFFFFFF)
    return f"0x{prefix}{suffix:x}"
