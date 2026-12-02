"""Edge-triggered optional rules. Never repeatedly enforce a profile."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Rules:
    enabled: bool = False
    on_battery: str = "power-saver"
    on_ac: str = "balanced"
    refresh_enabled: bool = False
    battery_rate: int = 0
    ac_rate: int = 0
    apply_startup: bool = False
    saved_profile: str = ""


class Automation:
    def __init__(self):
        self.last_source = None
        self.initialized = False

    def reset(self):
        self.last_source = None
        self.initialized = False

    def evaluate(self, ac_online, rules, power_state):
        if not rules.enabled or ac_online is None:
            return []
        initial = not self.initialized
        changed = self.initialized and ac_online != self.last_source
        self.last_source = ac_online
        self.initialized = True
        if not changed and not (initial and rules.apply_startup):
            return []
        actions = []
        if power_state.get("available") and not (power_state.get("holds") or power_state.get("conflicts") or power_state.get("battery_aware")):
            selected = rules.saved_profile if initial and rules.saved_profile else (rules.on_ac if ac_online else rules.on_battery)
            if selected in power_state.get("profiles", []) and selected != power_state.get("active"):
                actions.append(("profile", selected))
        if rules.refresh_enabled:
            rate = rules.ac_rate if ac_online else rules.battery_rate
            if rate:
                actions.append(("refresh", rate))
        return actions
