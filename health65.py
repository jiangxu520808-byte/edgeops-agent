"""Service-health evidence, independent of process liveness and inference quality."""

from collections import deque
from datetime import datetime
from threading import Lock

LABEL = {
    "unknown": "健康证据不足或状态正在变化。",
    "ready": "同一 VLM 进程的健康接口连续就绪。",
    "unready": "进程与端口仍在，VLM 健康接口连续未就绪。",
    "recovered": "同一进程曾连续未就绪，随后健康接口连续两次就绪。",
}


class Trend:
    def __init__(self):
        self.lock = Lock()
        self.clear()

    def clear(self):
        self.identity = None
        self.data = deque(maxlen=12)

    def update(self, p):
        with self.lock:
            try:
                dt = datetime.fromisoformat(p["observed_at_utc"])
                age = p["age_seconds"]
                if (
                    p["available"] is not True
                    or dt.tzinfo is None
                    or type(age) not in (int, float)
                    or not 0 <= age <= 12
                    or p["model_health"]["listener_owned"] is not True
                ):
                    raise ValueError()
                roles = []
                for name in ("vlm", "detector"):
                    s = p["roles"][name]
                    if (
                        s["boot_id"] != p["boot_id"]
                        or p[name + "_running"] is not True
                        or p["role_log_connection_verified"][name] is not True
                        or not all(type(s[k]) is int and s[k] > 0 for k in ("pid", "start_ticks"))
                    ):
                        raise ValueError()
                    roles.append((s["pid"], s["start_ticks"], s["program_sha256"]))
                key = (p["boot_id"], p["batch_id"], p["session_id"], *roles)
                value = p["model_health"]["ready"]
                if not all(key) or type(value) is not bool or roles[0][0] == roles[1][0]:
                    raise ValueError()
                if key != self.identity:
                    self.clear()
                    self.identity = key
                if self.data:
                    last, prior = self.data[-1]
                    gap = (dt - last).total_seconds()
                    if gap < 0 or (gap == 0 and value != prior):
                        raise ValueError()
                    if gap > 12:
                        self.data.clear()
                if not self.data or dt != self.data[-1][0]:
                    self.data.append((dt, value))
                flags = [v for _, v in self.data]
                if flags[-2:] == [False, False]:
                    return "unready"
                if flags[-2:] != [True, True]:
                    return "unknown"
                return (
                    "recovered"
                    if any(a == b == False for a, b in zip(flags, flags[1:]))
                    else "ready"
                )
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                self.clear()
                return "unknown"
