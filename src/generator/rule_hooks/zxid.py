"""
HOOK_ID: zxid
DESCRIPTION: ZooKeeper transaction ID (zxid) in hexadecimal, e.g. 0x100000001.
"""

import random


def generate() -> str:
    """生成 ZooKeeper 事务 ID 字符串"""
    epoch = random.randint(1, 10)
    counter = random.randint(1, 500)
    return f"0x{epoch:x}{counter:08x}"
