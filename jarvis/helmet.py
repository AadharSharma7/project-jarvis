"""An isolated bench simulator for each browser connection."""

import re
import time
from dataclasses import dataclass
from uuid import uuid4

ACTIONS = ("set_lights", "open_helmet", "close_helmet", "get_helmet_status")


def intent(text):
    words = re.sub(r"[^a-z ]", "", text.lower()).strip()
    words = re.sub(r"^(jarvis |please )+", "", words).removesuffix(" please")
    if words in ("open my helmet", "open the helmet", "open the faceplate"):
        return "open_helmet", {}
    if words in ("close my helmet", "close the helmet", "close the faceplate"):
        return "close_helmet", {}
    for enabled, mode in [(True, "on"), (False, "off")]:
        if words in (
            f"turn {mode} the lights",
            f"turn the lights {mode}",
            f"lights {mode}",
        ):
            return "set_lights", {"enabled": enabled}
    if words in ("status", "helmet status", "get helmet status"):
        return "get_helmet_status", {}
    return None, {}


@dataclass(frozen=True)
class MotionRequest:
    action: str
    request_id: str
    deadline: float


class Helmet:
    def __init__(self):
        self.lights = False
        self.faceplate = "open"
        self.pending: MotionRequest | None = None

    def run(self, name, args):
        if name not in ACTIONS or not isinstance(args, dict):
            return self.result("rejected")
        if name == "set_lights":
            if args.keys() != {"enabled"} or type(args["enabled"]) is not bool:
                return self.result("rejected")
            self.lights = args["enabled"]
        elif args:
            return self.result("rejected")
        elif name in ("open_helmet", "close_helmet"):
            self.pending = MotionRequest(name, str(uuid4()), time.monotonic() + 10)
            return self.result("confirmation_required")
        return self.result("completed")

    def console_state(self):
        request = self.pending
        if request:
            remaining_ms = int((request.deadline - time.monotonic()) * 1000)
            if remaining_ms > 0:
                return {
                    **self.result("confirmation_required"),
                    "confirmation": {
                        "action": request.action,
                        "request_id": request.request_id,
                        "remaining_ms": remaining_ms,
                    },
                }
            self.pending = None
            return self.result("expired")
        return self.result("ready")

    def confirm(self, action, request_id):
        request = self.pending
        if not request or time.monotonic() >= request.deadline:
            self.pending = None
            return self.result("expired")
        if request_id != request.request_id or action != request.action:
            return self.result("rejected")
        self.pending = None
        self.faceplate = "open" if action == "open_helmet" else "closed"
        return self.result("completed")

    def result(self, status):
        return {"status": status, "lights": self.lights, "faceplate": self.faceplate}
