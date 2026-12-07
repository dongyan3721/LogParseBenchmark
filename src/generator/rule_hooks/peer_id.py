"""
HOOK_ID: peer_id
DESCRIPTION: Server ID (myid) of a cluster member, e.g. 1, 2 or 3.
"""

import random


def generate() -> str:
    """生成节点编号字符串"""
    return str(random.randint(1, 5))
