"""
HOOK_ID: znode_path
DESCRIPTION: Hierarchical ZooKeeper znode path, e.g. /services/order-service or /zookeeper/config.
"""

import random

SAMPLE_ZNODES = [
    "/zookeeper/config",
    "/zookeeper/quota",
    "/services/order-service",
    "/services/payment-gateway",
    "/services/auth-provider",
    "/election/leader_n_0000000001",
    "/election/leader_n_0000000002",
    "/brokers/ids/1",
    "/config/topics/events",
    "/cluster/nodes/node-1",
    "/test/node-lock"
]


def generate() -> str:
    """生成合法的 ZNode 节点路径"""
    return random.choice(SAMPLE_ZNODES)
