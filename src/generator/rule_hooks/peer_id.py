"""
HOOK_ID: peer_id
DESCRIPTION: 生成分布式集群节点服务器 ID (myid)，例如 1, 2, 3
"""

import random


def generate() -> str:
    """生成节点编号字符串"""
    return str(random.randint(1, 5))
