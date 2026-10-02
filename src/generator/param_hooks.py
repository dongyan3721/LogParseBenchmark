"""
系统基础参数 Mock 钩子引擎
针对常见的系统级、网络级与分布式系统基础实体（如 IP、端口、Zxid、SessionId、ZNode 路径等），
提供基于规则与模式推断的高保真合成参数生成能力。
"""

import random
import time
import uuid
from typing import Dict, Any, List, Optional, Tuple


class SystemParamHooks:
    """
    提供分布式与系统日志中常见参数类型的生成钩子
    """

    # 常见网络地址池
    SAMPLE_IPS = [
        "192.168.1.10", "192.168.1.11", "192.168.1.12",
        "10.0.0.21", "10.0.0.22", "10.0.0.23",
        "127.0.0.1", "172.16.0.5", "172.16.0.8"
    ]

    # ZooKeeper / 分布式系统常见角色与状态
    ZK_STATES = ["LOOKING", "FOLLOWING", "LEADING", "OBSERVING"]
    CONNECTION_STATES = ["CONNECTED", "DISCONNECTED", "CONNECTING", "EXPIRED", "AUTH_FAILED"]

    # 常见 ZNode 路径
    SAMPLE_ZNODES = [
        "/zookeeper/config",
        "/services/order-service",
        "/services/payment-gateway",
        "/election/n_0000000001",
        "/election/n_0000000002",
        "/brokers/ids/1",
        "/config/topics/events",
        "/cluster/nodes/node-1"
    ]

    # 常见异常类名与简要描述
    SAMPLE_EXCEPTIONS = [
        "java.io.IOException: Connection reset by peer",
        "org.apache.zookeeper.KeeperException$SessionExpiredException: KeeperErrorCode = SessionExpired",
        "java.net.ConnectException: Connection refused",
        "java.net.SocketTimeoutException: Read timed out",
        "org.apache.zookeeper.KeeperException$NodeExistsException: KeeperErrorCode = NodeExists"
    ]

    @classmethod
    def generate_ipv4(cls) -> str:
        """生成合法的 IPv4 地址"""
        return random.choice(cls.SAMPLE_IPS)

    @classmethod
    def generate_port(cls) -> int:
        """生成系统常见端口（客户端连接 2181，集群通信 2888/3888 或临时端口）"""
        return random.choice([2181, 2888, 3888, 8080, 9092, random.randint(30000, 60000)])

    @classmethod
    def generate_socket_addr(cls) -> str:
        """生成标准 Socket 字符串，格式如 /192.168.1.10:2181"""
        return f"/{cls.generate_ipv4()}:{cls.generate_port()}"

    @classmethod
    def generate_session_id(cls) -> str:
        """生成 64 位十六进制格式的会话 ID (如 0x10000a23b400001)"""
        prefix = random.randint(1, 9)
        suffix = random.randint(0x1000000000000, 0xFFFFFFFFFFFFF)
        return f"0x{prefix}{suffix:x}"

    @classmethod
    def generate_zxid(cls) -> str:
        """生成 ZooKeeper 事务 ID (如 0x100000001)"""
        epoch = random.randint(1, 10)
        counter = random.randint(1, 500)
        return f"0x{epoch:x}{counter:08x}"

    @classmethod
    def generate_peer_id(cls) -> int:
        """生成节点 ID（如 1, 2, 3）"""
        return random.randint(1, 5)

    @classmethod
    def generate_znode_path(cls) -> str:
        """生成 ZNode 层次路径"""
        return random.choice(cls.SAMPLE_ZNODES)

    @classmethod
    def generate_uuid(cls) -> str:
        """生成标准 UUID"""
        return str(uuid.uuid4())

    @classmethod
    def generate_timestamp_ms(cls) -> int:
        """生成当前或相近的时间戳（毫秒）"""
        return int(time.time() * 1000) - random.randint(0, 100000)

    @classmethod
    def generate_file_path(cls) -> str:
        """生成快照或日志文件存储路径"""
        zxid = cls.generate_zxid()[2:]
        return f"/var/lib/zookeeper/data/version-2/snapshot.{zxid}"

    @classmethod
    def infer_and_generate(cls, var_name: str, code_context: str = "") -> Tuple[str, str]:
        """
        根据变量名、表达式和代码上下文推断最恰当的实体类型，并合成对应的值。
        返回: (生成的具体参数值, 实体类型标签)
        """
        v_lower = var_name.lower()
        c_lower = code_context.lower()

        # 1. 会话 ID
        if any(k in v_lower for k in ["session", "clientid", "sessionid"]):
            return cls.generate_session_id(), "SESSION_ID"

        # 2. 事务 ID / Zxid
        if any(k in v_lower for k in ["zxid", "txnid", "lastprocessedzxid"]):
            return cls.generate_zxid(), "ZXID"

        # 3. 网络地址 / IP / 端口
        if any(k in v_lower for k in ["addr", "sock", "remote", "channel", "host"]):
            if "port" in v_lower:
                return str(cls.generate_port()), "PORT"
            return cls.generate_socket_addr(), "SOCKET_ADDRESS"
        if "ip" in v_lower:
            return cls.generate_ipv4(), "IPV4"
        if "port" in v_lower:
            return str(cls.generate_port()), "PORT"

        # 4. 节点 ID / Server ID / Peer
        if any(k in v_lower for k in ["myid", "peerid", "serverid", "leader", "peer"]):
            return str(cls.generate_peer_id()), "NODE_ID"

        # 5. 路径相关 (Path / ZNode)
        if any(k in v_lower for k in ["path", "znode", "nodename"]):
            return cls.generate_znode_path(), "PATH"
        if any(k in v_lower for k in ["file", "dir", "snapshot"]):
            return cls.generate_file_path(), "FILE_PATH"

        # 6. 时间、超时与延迟
        if any(k in v_lower for k in ["time", "timeout", "delay", "latency", "interval", "duration", "tick"]):
            return str(random.choice([1000, 2000, 3000, 5000, 10000, 200])), "DURATION_MS"

        # 7. 布尔状态开关
        if any(k in v_lower for k in ["enable", "isvalid", "success", "failed", "closed", "flag"]):
            return random.choice(["true", "false"]), "BOOLEAN"

        # 8. 数量、容量与大小
        if any(k in v_lower for k in ["size", "count", "num", "length", "capacity", "limit"]):
            return str(random.randint(1, 1024)), "NUMBER"

        # 9. 状态类
        if "state" in v_lower:
            if "election" in c_lower or "quorum" in c_lower:
                return random.choice(cls.ZK_STATES), "STATE"
            return random.choice(cls.CONNECTION_STATES), "STATE"

        # 10. 异常处理
        if any(k in v_lower for k in ["exception", "error", "throwable", "cause"]):
            return random.choice(cls.SAMPLE_EXCEPTIONS), "EXCEPTION"

        # 11. 缺省安全降级
        # 若以大写常量命名，可能为配置项或枚举
        if var_name.isupper() and "_" in var_name:
            return random.choice(["true", "1024", "DEFAULT"]), "CONFIG_VALUE"

        # 默认返回具有现实意义的短标识符
        return f"val_{random.randint(100, 999)}", "GENERIC_PARAM"
