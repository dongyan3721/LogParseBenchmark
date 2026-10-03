"""
HOOK_ID: file_path
DESCRIPTION: 生成系统文件或持久化快照/日志路径，例如 /var/lib/data/version-2/snapshot.100
"""

import random


def generate() -> str:
    """生成文件路径字符串"""
    snap_id = random.randint(100, 999)
    return random.choice([
        f"/var/lib/zookeeper/data/version-2/snapshot.{snap_id:x}",
        f"/var/lib/zookeeper/data/version-2/log.{snap_id:x}",
        "/etc/zookeeper/conf/zoo.cfg",
        "/tmp/zookeeper/myid",
        "/var/log/zookeeper/zookeeper.log"
    ])
