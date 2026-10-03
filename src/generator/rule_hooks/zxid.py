"""
HOOK_ID: zxid
DESCRIPTION: 生成分布式事务或状态变更 ID (Zxid)，例如 0x100000001
"""

import random


def generate() -> str:
    """生成 ZooKeeper 事务 ID 字符串"""
    epoch = random.randint(1, 10)
    counter = random.randint(1, 500)
    return f"0x{epoch:x}{counter:08x}"
