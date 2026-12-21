"""A Codex statusline provider using newline-delimited MCP over stdio."""

import json
import os
import sys
from datetime import datetime
from pathlib import Path


URI = "ui://tps-statusline/footer"
TOOL = {
    "name": "statusline",
    "title": "Token speed statusline",
    "description": "Show the model, context, rate limits and token speed in the Codex footer.",
    "inputSchema": {"type": "object", "properties": {}},
    "_meta": {
        "openai/ui": {"entrypoints": [{"type": "statusline", "resourceUri": URI}]}
    },
}


class TpsTracker:
    """Output speed of the thread's latest model response, fed rollout lines in order."""

    def __init__(self, thread_id):
        self.thread_id = thread_id
        self.tps = None
        self._input_at = None

    def feed(self, line):
        try:
            item = json.loads(line)
            kind, payload = item["type"], item["payload"]
            # macOS 付属の python3 (3.9) の fromisoformat は末尾の Z を受け付けない。
            at = datetime.fromisoformat(item["timestamp"].replace("Z", "+00:00"))
            if kind == "token_usage_record":
                if payload["thread_id"] != self.thread_id:
                    return
                tokens = payload["usage"]["output_tokens"]
                seconds = (at - self._input_at).total_seconds() if self._input_at else 0
                self.tps = tokens / seconds if seconds > 0 else None
                self._input_at = at
            elif (
                (kind == "event_msg" and payload["type"] == "task_started")
                or (kind == "response_item" and payload.get("role") == "user")
                or (kind == "response_item" and payload["type"].endswith("_output"))
            ):
                self._input_at = at
        except (ValueError, KeyError, TypeError, AttributeError):
            pass


class Rollout:
    """Reads only the bytes appended to a thread's rollout since the last read."""

    def __init__(self, path, thread_id):
        self.path = path
        self.thread_id = thread_id
        self.offset = 0
        self.tracker = TpsTracker(thread_id)

    def tps(self):
        with open(self.path, "rb") as f:
            if os.fstat(f.fileno()).st_size < self.offset:
                self.offset = 0
                self.tracker = TpsTracker(self.thread_id)
            f.seek(self.offset)
            data = f.read()
        complete = data[: data.rfind(b"\n") + 1]
        self.offset += len(complete)
        for raw in complete.splitlines():
            self.tracker.feed(raw.decode("utf-8", "replace"))
        return self.tracker.tps


ROLLOUTS = {}


def thread_tps(thread_id):
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    paths = [
        *home.glob(f"sessions/*/*/*/rollout-*-{thread_id}.jsonl"),
        *home.glob(f"sessions/*/*/*/rollout-*-{thread_id}_*.jsonl"),
    ]
    if not paths:
        return None
    try:
        path = max(paths, key=lambda p: p.stat().st_mtime)
        rollout = ROLLOUTS.get(thread_id)
        if rollout is None or rollout.path != path:
            rollout = ROLLOUTS[thread_id] = Rollout(path, thread_id)
        return rollout.tps()
    except OSError:
        return None


def text(color, value):
    return {"type": "text", "props": {"color": color}, "children": [value]}


def render(state):
    """Return the UI tree for this resource read's thread."""
    thread = state.get("thread") or {}
    model = thread.get("model") or {}
    children = []
    if name := model.get("display_name"):
        if level := model.get("reasoning_level"):
            name = f"{name} {level}"
        children.append(text("status-model", name))
    if model.get("service_tier") == "fast":
        children.append({"type": "badge", "props": {"color": "warning"}, "children": ["fast"]})
    if cwd := (thread.get("workspace") or {}).get("cwd"):
        children.append(text("status-path", os.path.basename(cwd.rstrip("/")) or cwd))
    used = ((thread.get("usage") or {}).get("context") or {}).get("used_percentage")
    if used is not None:
        children.append(text("status-usage", f"ctx {round(used)}%"))
    limits = (state.get("account") or {}).get("rate_limits") or []
    if limits:
        limit = next((l for l in limits if l.get("limit_id") == "codex"), limits[0])
        for label, key in (("5h", "primary_limit"), ("wk", "secondary_limit")):
            percent = (limit.get(key) or {}).get("used_percent")
            if percent is not None:
                children.append(text("status-limit", f"{label} {round(percent)}%"))
    if isinstance(thread_id := thread.get("id"), str) and (tps := thread_tps(thread_id)) is not None:
        children.append(text("status-metadata", f"{tps:.1f} tok/s"))
    return {
        "type": "row",
        "props": {"gap": 1, "rowGap": 0, "wrap": "wrap"},
        "children": children,
    }


def respond(method, params):
    if method == "initialize":
        return {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": {"name": "tps-statusline", "version": "1.0"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call":
        if params.get("name") != TOOL["name"]:
            raise ValueError("Unknown tool name")
        return {
            "content": [{"type": "text", "text": f"The statusline resource is {URI}."}]
        }
    if method == "resources/list":
        return {
            "resources": [
                {"name": "footer", "uri": URI, "mimeType": "application/json"}
            ]
        }
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        if params.get("uri") != URI:
            raise ValueError("Unknown resource URI")
        state = params.get("_meta", {}).get("com.openai/codex-statusline-state", {})
        return {
            "contents": [
                {
                    "uri": URI,
                    "mimeType": "application/json",
                    "text": json.dumps(render(state), ensure_ascii=False),
                }
            ]
        }
    raise KeyError(method)


def main():
    for line in sys.stdin.buffer:
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or not isinstance(
                request.get("method"), str
            ):
                reply["error"] = {"code": -32600, "message": "Invalid request"}
            elif "id" not in request:
                continue
            else:
                reply["id"] = request["id"]
                reply["result"] = respond(request["method"], request.get("params", {}))
        except json.JSONDecodeError:
            reply["error"] = {"code": -32700, "message": "Parse error"}
        except KeyError:
            reply["error"] = {"code": -32601, "message": "Method not found"}
        except (TypeError, ValueError, AttributeError):
            reply["error"] = {"code": -32602, "message": "Invalid parameters"}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
