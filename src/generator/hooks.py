"""
持久化函数钩子引擎 (Persistent Function Hook Engine)
定义作用于日志模板各个占位槽 (<*>) 的可复用参数生成钩子 (SlotHook)。
支持根据规范动态生成具备高随机性与真实感的系统实体（IP、端口、Session、Zxid、路径、异常等），
并支持序列化存储与重构。
"""

import random
import time
import uuid
import re
from typing import Dict, Any, List, Optional, Tuple


class HookRegistry:
    """
    函数钩子注册表：提供各类系统实体的动态生成逻辑。
    每个钩子函数每次调用均可生成崭新、合法的动态数据。
    """

    SAMPLE_IPS = [
        "192.168.1.10", "192.168.1.11", "192.168.1.12", "192.168.1.15",
        "10.0.0.21", "10.0.0.22", "10.0.0.23", "10.0.0.35",
        "127.0.0.1", "172.16.0.5", "172.16.0.8", "172.16.0.12"
    ]

    ZK_STATES = ["LOOKING", "FOLLOWING", "LEADING", "OBSERVING"]
    CONNECTION_STATES = ["CONNECTED", "DISCONNECTED", "CONNECTING", "EXPIRED", "AUTH_FAILED"]

    SAMPLE_ZNODES = [
        "/zookeeper/config",
        "/services/order-service",
        "/services/payment-gateway",
        "/election/n_0000000001",
        "/election/n_0000000002",
        "/brokers/ids/1",
        "/config/topics/events",
        "/cluster/nodes/node-1",
        "/test/removeWatches"
    ]

    SAMPLE_EXCEPTIONS = [
        "java.io.IOException: Connection reset by peer",
        "org.apache.zookeeper.KeeperException$SessionExpiredException: KeeperErrorCode = SessionExpired",
        "java.net.ConnectException: Connection refused",
        "java.net.SocketTimeoutException: Read timed out",
        "org.apache.zookeeper.KeeperException$NodeExistsException: KeeperErrorCode = NodeExists",
        "java.io.FileNotFoundException: /tmp/jaas.conf (Permission denied)"
    ]

    @classmethod
    def generate_by_spec(cls, hook_type: str, params: Optional[Dict[str, Any]] = None) -> str:
        """根据钩子类型及配置参数生成动态实体值"""
        params = params or {}
        ht = hook_type.lower()

        # 1. 网络与地址类
        if ht == "ipv4":
            return random.choice(params.get("pool", cls.SAMPLE_IPS))
        elif ht == "port":
            if "choices" in params and params["choices"]:
                return str(random.choice(params["choices"]))
            if "default" in params:
                return str(params["default"])
            min_p = params.get("min", 2000)
            max_p = params.get("max", 60000)
            return str(random.randint(min_p, max_p))
        elif ht == "socket_addr":
            ip = random.choice(cls.SAMPLE_IPS)
            port = params.get("port", random.choice([2181, 2888, 3888, random.randint(30000, 60000)]))
            return f"/{ip}:{port}"

        # 2. 分布式系统唯一标识符
        elif ht == "session_id":
            prefix = params.get("prefix", random.randint(1, 9))
            suffix = random.randint(0x1000000000000, 0xFFFFFFFFFFFFF)
            return f"0x{prefix}{suffix:x}"
        elif ht == "zxid":
            epoch = params.get("epoch", random.randint(1, 10))
            counter = random.randint(1, 500)
            return f"0x{epoch:x}{counter:08x}"
        elif ht == "node_id" or ht == "peer_id":
            max_peers = params.get("max_peers", 5)
            return str(random.randint(1, max_peers))
        elif ht == "uuid":
            return str(uuid.uuid4())

        # 3. 存储与路径类
        elif ht == "znode_path":
            prefix = params.get("prefix", "")
            if prefix:
                rand_id = random.randint(1, 99)
                return f"{prefix.rstrip('/')}/node-{rand_id}" if not prefix.endswith(str(rand_id)) else prefix
            return random.choice(params.get("choices", cls.SAMPLE_ZNODES))
        elif ht == "file_path":
            dir_path = params.get("dir", "/var/lib/zookeeper/data/version-2")
            name = params.get("name", "snapshot")
            zxid = cls.generate_by_spec("zxid")[2:]
            return f"{dir_path.rstrip('/')}/{name}.{zxid}"

        # 4. Java 对象实例表示 (如 类名@内存哈希)
        elif ht == "object_instance":
            class_name = params.get("class_name", "java.lang.Object")
            # 模拟类似 @1a2b3c4d 的内存哈希
            hex_hash = f"{random.randint(0x10000000, 0xFFFFFFFF):08x}"
            if "state_pattern" in params:
                state_desc = params["state_pattern"].format(
                    session=cls.generate_by_spec("session_id"),
                    timeout=random.choice([10000, 20000, 30000])
                )
                return f"{class_name} [{state_desc}]"
            return f"{class_name}@{hex_hash}"

        # 5. 枚举选择器 (Enum / Categorical Choices)
        elif ht == "enum_choice":
            choices = params.get("choices", ["DEFAULT", "CUSTOM"])
            return str(random.choice(choices))

        # 6. 异常与错误消息
        elif ht == "exception_message":
            exc_class = params.get("class_name", "java.io.IOException")
            msg = params.get("message", "Operation failed")
            if "file_pattern" in params:
                f_path = params["file_pattern"].replace("{uuid}", str(uuid.uuid4())[:8])
                return f"{exc_class}: {f_path} ({msg})"
            return f"{exc_class}: {msg}"

        # 7. 格式化模板钩子
        elif ht == "formatted_pattern":
            pattern = params.get("pattern", "val_{rand}")
            rand_val = random.randint(100, 999)
            hex_val = f"{random.randint(0x1000, 0xFFFF):x}"
            return pattern.replace("{rand}", str(rand_val)).replace("{hex}", hex_val)

        # 8. 时间、布尔与数值
        elif ht == "duration_ms":
            return str(random.choice(params.get("choices", [100, 200, 500, 1000, 2000, 3000, 5000, 10000])))
        elif ht == "boolean":
            return random.choice(["true", "false"])
        elif ht == "number":
            min_v = params.get("min", 1)
            max_v = params.get("max", 1024)
            return str(random.randint(min_v, max_v))

        # 兜底通用字符串
        return f"val_{random.randint(100, 999)}"

    @classmethod
    def infer_default_hook(cls, var_name: str, code_context: str = "") -> "SlotHook":
        """
        在未接入大模型或大模型离线时，根据变量名与上下文启发式推断并绑定默认钩子
        """
        v = var_name.lower()
        c = code_context.lower()

        if any(k in v for k in ["session", "clientid", "sessionid"]):
            return SlotHook(0, "session_id", {})
        elif any(k in v for k in ["zxid", "txnid"]):
            return SlotHook(0, "zxid", {})
        elif "port" in v:
            return SlotHook(0, "port", {"choices": [2181, 2888, 3888, 8080]})
        elif any(k in v for k in ["addr", "sock", "remote", "channel", "host"]):
            return SlotHook(0, "socket_addr", {})
        elif any(k in v for k in ["myid", "peerid", "serverid", "leader"]):
            return SlotHook(0, "node_id", {"max_peers": 5})
        elif any(k in v for k in ["path", "znode"]):
            return SlotHook(0, "znode_path", {})
        elif any(k in v for k in ["file", "snapshot"]):
            return SlotHook(0, "file_path", {})
        elif any(k in v for k in ["time", "timeout", "delay", "latency"]):
            return SlotHook(0, "duration_ms", {})
        elif any(k in v for k in ["enable", "isvalid", "success", "failed", "flag"]):
            return SlotHook(0, "boolean", {})
        elif any(k in v for k in ["size", "count", "num", "length", "capacity", "limit"]):
            return SlotHook(0, "number", {"min": 1, "max": 1024})
        elif "state" in v:
            choices = cls.ZK_STATES if "election" in c or "quorum" in c else cls.CONNECTION_STATES
            return SlotHook(0, "enum_choice", {"choices": choices})
        elif any(k in v for k in ["exception", "error", "throwable", "cause"]):
            return SlotHook(0, "enum_choice", {"choices": cls.SAMPLE_EXCEPTIONS})

        return SlotHook(0, "formatted_pattern", {"pattern": f"{var_name}_{{rand}}"})


class SlotHook:
    """
    单个参数占位槽位绑定的持久化生成钩子。
    包含槽位索引、钩子类别、生成器参数以及执行方法。
    """

    def __init__(self, slot_index: int, hook_type: str, params: Optional[Dict[str, Any]] = None):
        self.slot_index = slot_index
        self.hook_type = hook_type
        self.params = params or {}

    def generate(self) -> str:
        """调用注册表中的对应生成函数，吐出崭新的实体参数"""
        return HookRegistry.generate_by_spec(self.hook_type, self.params)

    def to_dict(self) -> Dict[str, Any]:
        """序列化为 JSON 兼容字典"""
        return {
            "slot_index": self.slot_index,
            "hook_type": self.hook_type,
            "params": self.params
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SlotHook":
        """从字典还原 SlotHook 实例"""
        return cls(
            slot_index=data.get("slot_index", 0),
            hook_type=data.get("hook_type", "formatted_pattern"),
            params=data.get("params", {})
        )
