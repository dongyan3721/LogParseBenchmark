"""
HOOK_ID: ipv4
DESCRIPTION: IPv4 address, e.g. 192.168.1.10 or 10.0.0.21.
"""

import random

SAMPLE_IPS = [
    "192.168.1.10", "192.168.1.11", "192.168.1.12", "192.168.1.15",
    "10.0.0.21", "10.0.0.22", "10.0.0.23", "10.0.0.35",
    "127.0.0.1", "172.16.0.5", "172.16.0.8", "172.16.0.12"
]


def generate() -> str:
    """生成随机 IPv4 地址字符串"""
    return random.choice(SAMPLE_IPS)
