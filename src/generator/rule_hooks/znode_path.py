"""
HOOK_ID: znode_path
DESCRIPTION: 生成合法的分布式协调服务分层路径 (ZNode)，例如 /services/order-service, /zookeeper/config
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
