"""Evidence summarization shared by the local UI and the offline replay. No network or writes."""

import hashlib
import json
import re
from math import isfinite

STATUS = "get_device_status"
LOGS = "read_service_logs"
PUBLIC = (
    "device_id",
    "source_mode",
    "fresh",
    "source_state",
    "last_heartbeat",
    "heartbeat_age_seconds",
    "camera_connected",
    "service_running",
    "independent_vlm_running",
    "execution_capable",
    "gpu_temp_c",
    "memory_used_mb",
    "memory_total_mb",
    "synthetic",
    "exit_code",
)
LABELS = {
    "confirmed": "设备状态工具的本机回执与云端结果一致。",
    "after_send": "本机已发送 HTTP 200，云端报告 105012。回包在哪一段延迟仍待核对。",
    "no_ingress": "云端报告 105012，本机未记录该次工具入站。",
    "local_incomplete": "云端报告 105012，本机缺少完整的成功回执。",
    "unknown": "回执缺失、重复或无法唯一关联，暂不定位超时环节。",
}


def wire(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def compact(snapshot):
    """Keep full snapshots in SQLite. Publish only the state needed for this read."""
    result = {k: snapshot[k] for k in PUBLIC if k in snapshot}
    p = snapshot.get("process_evidence") or {}
    data = {
        k: p[k]
        for k in ("available", "age_seconds", "detector_running", "vlm_running", "health_state")
        if k in p
    }
    health = p.get("model_health") or {}
    data["model_health"] = {k: health.get(k) for k in ("ready", "listener_owned")}
    result["process_evidence"] = data
    return result


def classify(code, arrived, complete):
    if code in ("105012", "AgentArts.105012"):
        if arrived is False:
            return "no_ingress"
        if arrived is True:
            return "after_send" if complete else "local_incomplete"
    if code == "0" and complete and arrived is True:
        return "confirmed"
    return "unknown"


def paired(events):
    if not events or len(events) % 2:
        raise ValueError("unpaired")
    previous = -1
    for start, end in zip(events[::2], events[1::2]):
        if not (
            start["event"] == "plugin_start"
            and end["event"] == "plugin_end"
            and end.get("tool") in (None, start["tool"])
            and previous < start["seq"] < end["seq"]
        ):
            raise ValueError("ambiguous pair")
        previous = end["seq"]
        yield start["tool"], end["code"]


def bound(case, proof, tool, code):
    val = proof["validation"]
    r = val["routing"]
    link = proof["link61"]
    inv = r["invocation_id"]
    if not (
        re.fullmatch("[a-f0-9]{32}", inv)
        and inv == val["invocation_id"] == link["invocation_id"]
        and not r["overflow"]
        and not r["unbound_rejections"]
        and proof["plugin_events60"] == r["signals"]
        and proof["stream_completed"] is True
    ):
        raise ValueError("invocation")
    attempts = [a for a in r["attempts"] if a["tool"] == tool]
    incoming = [a for a in link["ingress"] if a["tool"] == tool]
    receipts = [a for a in proof["callback_receipts"] if a["tool"] == tool]
    traces = [t for t in case["traces"] if t["tool"] == tool]
    if not (attempts or incoming or receipts or traces):
        return classify(code, False, False), None
    if len(attempts) != 1 or len(incoming) != 1:
        raise ValueError("ambiguous ingress")
    a, b = attempts[0], incoming[0]
    if not (a["span"] == b["span"] and re.fullmatch("[a-f0-9]{16}", a["span"])):
        raise ValueError("span")
    if not all(x["status"] == 200 and x["sent"] is True for x in (a, b)):
        return classify(code, True, False), None
    if len(receipts) != 1 or len(traces) != 1:
        raise ValueError("ambiguous receipt")
    t = traces[0]
    ack = receipts[0]
    data = t["result"]
    if not (
        a["mode"] == "forwarded"
        and t["success"]
        and t["case_id"] == ack["case_id"] == case["id"]
        and t["payload"]["invocation_id"] == inv
        and ack["device_id"] == case["device_id"]
        and ack["http_status"] == 200
        and ack["capture_incomplete"] is False
    ):
        raise ValueError("binding")
    choices = [data]
    if tool == STATUS:
        if (
            data["device_id"] != case["device_id"]
            or data["source_mode"] != "observer"
            or data.get("synthetic")
        ):
            raise ValueError("device")
        choices.append(compact(data))
    if not any(
        len(wire(x)) == a["size"]
        and hashlib.sha256(wire(x)).hexdigest() == ack["response_sha256"]
        for x in choices
    ):
        raise ValueError("body")
    return classify(code, True, True), data


def timeline(case, review):
    """Project only verified values. Never copy free-form model output into a fallback."""
    empty = dict(
        state="unknown", notes=[LABELS["unknown"]], supplement=False, allows_action=False
    )
    try:
        if review["case_id"] != case["id"] or any(
            t["case_id"] != case["id"] for t in case["traces"]
        ):
            return empty
        finals = [t for t in case["traces"] if t["tool"] == "invoke_agentarts"]
        if len(finals) != 1:
            return empty
        proof = finals[0]["result"]
        routing = proof["validation"]["routing"]
        if routing != review["routing"]:
            return empty
        steps = list(paired(routing["signals"]))
        timed = [n for n, c in steps if c in ("105012", "AgentArts.105012")]
        focus = timed[0] if len(timed) == 1 else STATUS
        if len(timed) > 1 or focus not in (STATUS, LOGS, "get_case"):
            return empty
        codes = [c for n, c in steps if n == focus]
        if len(codes) != 1:
            return empty
        state, data = bound(case, proof, focus, codes[0])
        if state == "unknown":
            return empty
        notes = [LABELS[state].replace("设备状态工具", focus)]
        for tool in (STATUS, LOGS):
            seq = [c for n, c in steps if n == tool]
            if len(seq) != 1:
                continue
            _, value = bound(case, proof, tool, seq[0])
            if value is None:
                continue
            if tool == STATUS:
                age = value.get("heartbeat_age_seconds")
                if (
                    value.get("fresh") is True
                    and type(age) in (int, float)
                    and isfinite(age)
                    and 0 <= age <= 10
                ):
                    notes.append("本机在该次采样时取得有效心跳。")
                if (value.get("process_evidence") or {}).get("available") is False:
                    notes.append("当时缺少独立进程证据，服务是否运行未知。")
            elif value["available"] is False:
                notes.append("当时没有可用服务日志。")
        if any(
            a["status"] == 409
            and a["tool"] == "get_case"
            and a.get("reason") == "unexpected_or_stale"
            for a in routing["attempts"]
        ) and not any(a["tool"] == "record_diagnosis" for a in routing["attempts"]):
            notes.append("缺少诊断写回，网关已拒绝乱序回读。")
        missing = not review["published"]
        if missing:
            notes.append("保留原工单，核对同一调用的回调与云端记录。仅供排查，不据此认定恢复。")
        return dict(state=state, tool=focus, notes=notes, supplement=missing, allows_action=False)
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, AttributeError):
        return empty
