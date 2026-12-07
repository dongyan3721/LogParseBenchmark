"""
HOOK_ID: exception_msg
DESCRIPTION: Java or system exception message, e.g. java.io.IOException: Connection reset by peer.
"""

import random

EXCEPTIONS = [
    "java.io.IOException: Connection reset by peer",
    "org.apache.zookeeper.KeeperException$SessionExpiredException: KeeperErrorCode = SessionExpired",
    "java.net.ConnectException: Connection refused",
    "java.net.SocketTimeoutException: Read timed out",
    "org.apache.zookeeper.KeeperException$NodeExistsException: KeeperErrorCode = NodeExists",
    "java.io.FileNotFoundException: /tmp/jaas.conf (Permission denied)",
    "java.lang.IllegalArgumentException: Invalid transaction state"
]


def generate() -> str:
    """生成异常文本字符串"""
    return random.choice(EXCEPTIONS)
