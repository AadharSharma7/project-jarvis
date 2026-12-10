"""An isolated bench simulator for each browser connection."""

import re
import time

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


class Helmet:
    def __init__(self):
        self.lights = False
        self.faceplate = "open"
        self.pending_until = 0

    def run(self, name, args, text):
        if name == "get_helmet_status" and args == {}:
            return self.result("completed")
        if (name, args) != intent(text) or name not in ACTIONS:
            return self.result("rejected")
        if name == "set_lights" and type(args["enabled"]) is bool:
            self.lights = args["enabled"]
        elif name == "open_helmet":
            self.faceplate = "open"
        elif name == "close_helmet":
            self.pending_until = time.monotonic() + 10
            return self.result("confirmation_required")
        else:
            return self.result("rejected")
        return self.result("completed")

    def confirm(self):
        valid = self.pending_until > time.monotonic()
        self.pending_until = 0
        if valid:
            self.faceplate = "closed"
        return self.result("completed" if valid else "expired")

    def result(self, status):
        return {"status": status, "lights": self.lights, "faceplate": self.faceplate}
