"""Random jammer: a slow, unattended fault injector that keeps changing the UL interference.

Role in the demo
----------------
The manual jammer (dashboard step 2) shows one fault at a time. In random mode this task drives the same UL
channel emulator (interference/zmq_interferer.py, POST /interference) by itself and lets the whole chain run
without a presenter: the jammer appears, moves, changes kind (narrowband, pulsed, wideband) and goes away, and
the incident classifier, the NOC agent (auto-run) and AgentRAN's closed loop have to keep up with it.

Changes are deliberately slow (a dwell of `min_s`..`max_s` seconds, 60-150 s by default) so each state lasts
long enough for the alarm, a NOC session (~1-2 min) and an AgentRAN verify cycle to complete.

`next_event()` is pure (settings + label from a random generator) so it can be tested; `RandomJammer` owns the
asyncio task, posts the settings and reports each change on the event bus.
"""

import asyncio
import random
import time

NOF_PRB = 106

# (kind, weight) of the next jammer state; "off" gives the network a clean period to recover and release blocks.
KINDS = [("narrowband", 0.50), ("pulsed", 0.15), ("wideband", 0.10), ("off", 0.25)]
OFF_AFTER_JAM = 0.6  # after a jammer state, probability that a clean period follows (else the jammer moves)


def next_event(rng: random.Random, prev_kind: str | None = None) -> tuple[str, dict, str]:
    """Pick the next jammer state. Returns (kind, interferer settings for POST /interference, short label).

    narrowband: 6-20 PRBs anywhere on the carrier, INR 18-30 dB (an alarm-raising, blankable jammer -> RAN-003)
    pulsed:     the same with a 50 % duty cycle (intermittent jammer, like a radar)
    wideband:   the whole carrier at INR 6-10 dB (noise rise, nothing to blank -> RAN-004)
    off:        jammer switched off
    """
    if prev_kind and prev_kind != "off" and rng.random() < OFF_AFTER_JAM:
        kind = "off"
    else:
        kinds = [k for k, _ in KINDS if k != prev_kind or k == "narrowband"]
        kind = rng.choices(kinds, weights=[w for k, w in KINDS if k in kinds])[0]
    if kind == "off":
        return kind, {"enabled": False}, "jammer off"
    if kind == "wideband":
        inr = rng.randint(6, 10)
        return kind, {"enabled": True, "prb_start": 0, "prb_stop": NOF_PRB, "inr_db": inr, "duty_cycle": 1.0}, \
            f"wideband 0-{NOF_PRB - 1} +{inr} dB"
    width = rng.randint(6, 20)
    start = rng.randint(0, NOF_PRB - width)
    inr = rng.randint(18, 30)
    duty = 0.5 if kind == "pulsed" else 1.0
    label = f"{kind} PRB {start}-{start + width - 1} +{inr} dB" + (" (50 % duty)" if duty < 1 else "")
    return kind, {"enabled": True, "prb_start": start, "prb_stop": start + width, "inr_db": inr,
                  "duty_cycle": duty}, label


class RandomJammer:
    """Background task that applies a new random jammer state every `min_s`..`max_s` seconds.

    `post(settings)` sends the settings to the interferer and returns its reply; `emit(type, data)` publishes on
    the demo event bus. `status()` is shown on the dashboard (current state, time of the next change).
    """

    def __init__(self, post, emit, min_s: float = 60, max_s: float = 150, seed: int | None = None):
        self.post, self.emit = post, emit
        self.min_s, self.max_s = min_s, max_s
        self.rng = random.Random(seed)
        self.task: asyncio.Task | None = None
        self.kind: str | None = None
        self.label = ""
        self.next_t: float | None = None
        self.changes = 0

    @property
    def enabled(self) -> bool:
        return self.task is not None and not self.task.done()

    def start(self, min_s: float | None = None, max_s: float | None = None):
        """Start (or restart with new dwell limits) the random sequence; the first change is immediate."""
        self.min_s = max(20.0, float(min_s or self.min_s))
        self.max_s = max(self.min_s, float(max_s or self.max_s))
        self.stop()
        self.task = asyncio.create_task(self._run())

    def stop(self):
        """Stop changing the jammer. The current jammer setting stays as it is."""
        if self.task:
            self.task.cancel()
        self.task, self.next_t = None, None

    async def _run(self):
        while True:
            kind, settings, label = next_event(self.rng, self.kind)
            try:
                await self.post(settings)
            except Exception as e:  # noqa: BLE001 - interferer down: report and retry later
                self.emit("random_jammer", {"error": repr(e)})
            else:
                self.kind, self.label, self.changes = kind, label, self.changes + 1
            dwell = self.rng.uniform(self.min_s, self.max_s)
            self.next_t = time.time() + dwell
            self.emit("random_jammer", {"kind": kind, "label": label, "settings": settings,
                                        "next_in_s": round(dwell)})
            await asyncio.sleep(dwell)

    def status(self) -> dict:
        return {"enabled": self.enabled, "kind": self.kind, "label": self.label, "changes": self.changes,
                "next_change_t": self.next_t, "min_s": self.min_s, "max_s": self.max_s}
