"""
HOOK_ID: port
DESCRIPTION: Network port number, e.g. 2181, 2888, 3888, 8080 or 43921.
"""

import random


def generate() -> str:
    """生成合法端口号字符串"""
    common_ports = [2181, 2888, 3888, 8080, 9092, 443, 80]
    if random.random() < 0.6:
        return str(random.choice(common_ports))
    return str(random.randint(10000, 60000))
