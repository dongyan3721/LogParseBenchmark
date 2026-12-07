"""
HOOK_ID: socket_addr
DESCRIPTION: Socket address formatted as /<ip>:<port>, e.g. /192.168.1.10:2181.
"""

import random

SAMPLE_IPS = [
    "192.168.1.10", "192.168.1.11", "10.0.0.21", "10.0.0.22",
    "127.0.0.1", "172.16.0.5"
]


def generate() -> str:
    """生成套接字地址字符串"""
    ip = random.choice(SAMPLE_IPS)
    port = random.choice([2181, 2888, 3888, random.randint(30000, 60000)])
    return f"/{ip}:{port}"
