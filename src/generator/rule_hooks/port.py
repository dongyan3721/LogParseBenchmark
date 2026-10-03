"""
HOOK_ID: port
DESCRIPTION: 生成网络服务端口号，例如 2181, 2888, 3888, 8080 或 43921
"""

import random


def generate() -> str:
    """生成合法端口号字符串"""
    common_ports = [2181, 2888, 3888, 8080, 9092, 443, 80]
    if random.random() < 0.6:
        return str(random.choice(common_ports))
    return str(random.randint(10000, 60000))
