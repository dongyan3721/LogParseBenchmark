"""
HOOK_ID: mac_address
DESCRIPTION: 生成随机合法标准 MAC 物理网卡地址，例如 00:1A:2B:3C:4D:5E
"""

import random


def generate() -> str:
    """生成随机 MAC 地址字符串"""
    return ":".join(f"{random.randint(0, 255):02X}" for _ in range(6))
