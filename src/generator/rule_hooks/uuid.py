"""
HOOK_ID: uuid
DESCRIPTION: Standard UUID, e.g. 550e8400-e29b-41d4-a716-446655440000.
"""

import uuid


def generate() -> str:
    """生成随机 UUID 字符串"""
    return str(uuid.uuid4())
