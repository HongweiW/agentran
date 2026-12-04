"""Tests of the UE-spur handling and the random jammer, without a running RAN. Run: python -m e2.test_spur_guard

Role in the demo: a UE's static spurs (tested with a multi-PRB set, 3, 5 and 69-71) must never raise an interference alarm, whatever the UE's
load does to them, while a real jammer over the same PRBs must still be seen as one contiguous range. The random
jammer must only produce settings the channel emulator accepts and keep returning to a clean carrier.
"""

import random

from agentran_ocudu.random_jammer import NOF_PRB, next_event
from e2.ocudu_e2_shim import parse_prbs, spur_guard

N = 106
SPURS = set(parse_prbs("3,5,69-71"))


def iot_with(ranges_db):
    """Flat 0 dB IoT with {(start, stop): dB} raised."""
    iot = [0.0] * N
    for (a, b), v in ranges_db.items():
        for i in range(a, b):
            iot[i] = v
    return iot


def test_parse_prbs():
    assert parse_prbs("3,5,69-71") == [3, 5, 69, 70, 71]
    assert parse_prbs("") == []


def test_spurs_alone_are_capped_to_neighbours():
    # the live failure: spurs +12..+29 dB over a baseline captured while the UE filled the carrier
    iot = iot_with({(3, 4): 12.1, (5, 6): 24.2, (69, 70): 27.1, (70, 71): 29.3, (71, 72): 16.7})
    out = spur_guard(iot, SPURS)
    assert max(out) <= 0.0, [(i, v) for i, v in enumerate(out) if v > 0]


def test_jammer_over_spurs_stays_contiguous():
    iot = iot_with({(60, 80): 25.0})
    iot[70] = 40.0  # spur on top of the jammer
    out = spur_guard(iot, SPURS)
    assert all(out[i] >= 25.0 for i in range(60, 80)), out[60:80]
    assert out[70] == 25.0  # spur excess removed, jammer level kept


def test_jammer_next_to_spur_does_not_leak_into_it():
    iot = iot_with({(72, 90): 20.0, (69, 72): 28.0})
    out = spur_guard(iot, SPURS)
    assert out[69] <= 0.0  # lower side (PRB 68) is clean -> min of the two sides


def test_none_values_pass_through():
    iot = iot_with({})
    iot[5] = None
    iot[4] = None
    out = spur_guard(iot, SPURS)
    assert out[5] is None and out[4] is None


def test_random_jammer_settings_are_valid_and_return_to_off():
    rng, prev, kinds = random.Random(7), None, []
    for _ in range(400):
        kind, s, label = next_event(rng, prev)
        kinds.append(kind)
        if s["enabled"]:
            assert 0 <= s["prb_start"] < s["prb_stop"] <= NOF_PRB, s
            assert 6 <= s["inr_db"] <= 30 and s["duty_cycle"] in (0.5, 1.0), s
            assert label
        prev = kind
    assert {"narrowband", "pulsed", "wideband", "off"} <= set(kinds)
    assert kinds.count("off") > len(kinds) / 4  # clean periods are frequent so blocks get released


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("ok  ", t.__name__)
    print(f"{len(tests)} passed")
