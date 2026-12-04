# AgentRAN × oCUDU × NOC reasoning: UL interference demo

An end-to-end agentic network demo on one machine. It needs no SDR and no model training:

1. A **real 5G SA stack** (oCUDU gNB, OAI `nr-uesoftmodem` UE, Open5GS) runs over ZMQ on a TDD band n41 20 MHz cell, with a UL channel emulator in between that can inject narrowband interference on any PRB range.
2. **Standard-style counters** come out of the gNB: per-UE UL SINR/MCS/BLER/throughput (oCUDU JSON metrics), plus a new per-PRB UL noise-plus-interference counter (interference over thermal, IoT) from a PHY-tap plugin.
3. An **incident classifier** correlates the performance counters (PM / KPMs) into a classified incident: an RTWP / UL-interference alarm at carrier level, as an OSS threshold-crossing alarm would. The shim pushes it a KPM report every second over a subscription (websocket `/kpm/subscribe`, in the style of an E2SM-KPM REPORT subscription), and the classifier evaluates the catalogue's detection rules on each report.

   > **Not an FM alarm monitor.** This module was called the *alarm monitor*, which suggested it watches fault-management (FM) alarms from the gNB. It does not: the gNB raises no FM alarms in this demo, and the classifier reads no alarm feed. Its only input is PM counters (per-PRB IoT, RTWP, UL SINR/BLER/MCS/throughput). It correlates several of them against a learned healthy baseline, decides which alarm type (incident class) they add up to, and *derives* the alarm (problem code, severity, probable causes, SOP) that opens the NOC incident.
4. The **NOC reasoning agent** from NeMo-Skills (`recipes/noc-reasoning-agent`) works the incident. It uses the recipe's prompt, its 17 tool schemas and its `ran_interference_mitigation` SOP, running on a local **Nemotron-3-Nano** served by vLLM. Its tools are answered from the **live network** instead of replayed work logs. It localises the interference to PRBs and decides to blank them.
5. Its `apply_configuration` hands the intent to the **AgentRAN PRB interference agent** (BaseAgent/SharedState, MCP tools, Nemotron). That agent picks the UL PRB blocklist under guardrails and pushes it to the **oCUDU scheduler** at runtime (`prb_blocklist_set`). It then verifies the KPIs and keeps supervising in closed loop. When the interferer goes away, it releases the PRBs.

```
 OAI UE ──UL─► zmq_interferer.py ──► oCUDU gNB ──JSON metrics (ws :8101)──┐
   ▲            (noise floor +        │  PHY tap: per-PRB N+I (udp :55555)─┼─► E2-like shim :8180 ──► incident classifier
   └────DL──────  narrowband jammer)  │                                    │        ▲    │                 │
                                      └◄── prb_blocklist_set (ws :8101) ◄──┘        │    │ KPMs            ▼ incident
                                                                                    │    ▼          NOC reasoning agent
                                                         MCP (mcp_ocudu.py) ◄── AgentRAN PRB       (recipe prompt + SOP
                                                                                interference agent ◄── + live tools)
                                                                                    ▲  apply_configuration (intent)
                                                    Nemotron-3-Nano-30B-A3B (vLLM :8000) used by both agents
```

## What is where

| Path | What |
| --- | --- |
| `$OCUDU_DIR` (default `~/agentran_demo/ocudu`) | Not in this repo: a clone of `gitlab.com/ocudu/ocudu` at commit `ea1f0fe` with `ocudu_patches/` applied, built in `build/` (see [Requirements](#requirements)) |
| `ocudu_patches/0001-…patch` | The oCUDU changes as a patch (apply on `ea1f0fe`) |
| `configs/` | gNB (`gnb_zmq_tdd_n41_20mhz.yml`, ZMQ TDD n41 20 MHz), OAI UE (`oai_ue.conf`), Open5GS env and a trimmed `open5gs-5gc.yml` |
| `docker/` | Compose project `agentran-ocudu`: core (`agentran_5gc`, net `agentran_ran` 10.63.1.0/24), iperf3 sink, OAI UE runtime container (runs the host-built `nr-uesoftmodem`, mounted read-only) |
| `interference/zmq_interferer.py` | UL channel emulator / ZMQ broker with REST control (:8190) and a per-PRB spectrum view |
| `e2/ocudu_e2_shim.py` | E2-like shim: metrics websocket + PHY-tap UDP → REST KPMs, IoT baseline (p90 per PRB) with the UE spur guard, control → remote commands |
| `e2/test_spur_guard.py` | Spur-guard and random-jammer tests (`python -m e2.test_spur_guard`) |
| `agentran_ocudu/interference_agent.py` | AgentRAN PRB interference agent (closed loop / on demand) |
| `agentran_ocudu/mcp_ocudu.py` | MCP server with the oCUDU control tools (counterpart of `mcp_local_UL.py`) |
| `agentran_ocudu/noc_live.py` | NOC agent: recipe prompt, tools and SOP, live tool backends |
| `agentran_ocudu/incident_classifier.py` | Incident classifier (formerly `alarm_monitor.py`; it does not monitor FM alarms). Correlates the PM counters of every pushed KPM report (1 s period, 8 s window) into alarm types with the catalogue's detection rules; raise / clear lifecycle per type; KPI baseline |
| `telemetry/catalogue.yaml` | Counter and alarm catalogue: what each counter means and where it comes from; per alarm type the detection rule, problem code, probable causes, SOP and the counters to check by role |
| `telemetry/catalogue.py` | Deterministic logic over the catalogue: `classify` (counters → alarm type), `find_counters`, `get_counters`, `correlate` (alarm → counters, compared with the value before the onset) |
| `telemetry/mcp_telemetry.py` | The same functions as a read-only MCP server for any agent |
| `telemetry/test_catalogue.py` | Classification and lookup tests on synthetic reports (`python -m telemetry.test_catalogue`) |
| `agentran_ocudu/random_jammer.py` | Random jammer: changes the jammer by itself every 60-150 s (narrowband, pulsed, wideband, off) so the whole chain runs unattended |
| `agentran_ocudu/demo_server.py`, `static/` | Orchestrator + dashboard (:7870): overview, NOC-agent page, AgentRAN page, message flow |
| `scripts/ran.sh`, `scripts/demo.sh` | Start/stop the RAN, and the whole demo |
| `scripts/llm.sh` | Start/stop Nemotron in vLLM (`up/down/status/logs/wait`), container `edge_llm`; ready in about 75 s once the weights are cached |
| `agentran_ocudu/recipe_core.py` | Reads the NOC recipe's prompt, tool schemas and SOPs from `NOC_RECIPE_DIR`, plus the tool-call and close-code parsers |
| `requirements.txt`, `local.env.example` | Python packages for the host processes; per-site paths (copy to the git-ignored `local.env`) |
| `scripts/scenario_ul_interference.py` | Scripted, unattended run of the scenario |
| `docs/agentran-interference-loop.html` | Interactive explainer: components, the per-PRB interference counter, the PRB blocklist and a message-by-message replay of a verified run (open in a browser) |
| `docs/agentran-demo-code-map.html` | Code map for maintainers: what is new or reused (oCUDU, AgentRAN, NOC recipe), processes, main functions with line numbers, call paths, decision logic, data contracts and how to extend each part |

### oCUDU changes (`ocudu_patches/`)

* `include/ocudu/scheduler/sched_prb_blocklist.h`: a lock-free, per-cell UL/DL PRB blocklist (atomics).
* `lib/scheduler/ue_scheduling/intra_slice_scheduler.cpp`: blocked PRBs are marked as used when the UE PDSCH/PUSCH grants are built. Common channels (SSB, SIB, RAR, Msg3, PUCCH, fallback) are unaffected.
* `apps/units/flexible_o_du/o_du_high/du_high/commands/du_high_remote_commands.*`, `o_du_high_unit_factory.cpp`: two new remote-control commands:
  * `{"cmd":"prb_blocklist_set","cell_index":0,"direction":"ul","ranges":[[20,36]]}` (ranges are `[start, stop)` CRBs; `[]` clears)
  * `{"cmd":"prb_blocklist_get"}`
* `plugins/prb_interference_tap/`: a PHY tap (oCUDU's existing `phy_tap` plugin hook, enabled with `expert_phy.enable_phy_tap`). Every received UL slot it measures noise plus interference (N+I) per PRB, and it reports per-PRB N+I, max N+I, RSSI and the **PUSCH usage map** every 500 ms as JSON over UDP. N+I is measured in two places:
  * On PRBs without PUSCH or PUCCH: the mean RE power. A ±2 PRB guard next to a PUSCH allocation keeps the UE's own in-band emission out.
  * Inside the UE's PUSCH allocation: the empty DM-RS REs. oCUDU leaves both DM-RS CDM groups without data, so in DM-RS symbols the odd subcarriers of a single-port PUSCH carry no signal, only N+I. Interference is therefore measured even when the UE uses every PRB.
  * The PUSCH usage map (`pusch_use`) is the fraction of UL slots in which each PRB carried PUSCH. It shows where the scheduler put the UE.

## Counters and alarms: the catalogue

Knowledge about counters lives in one versioned file, `telemetry/catalogue.yaml`, and is used in two directions:

* **Counters → alarm type (classification)** happens in the incident classifier. It works on PM counters only; the alarm it raises is derived from them, not received from an FM source.
  * The incident classifier runs every alarm type's detection rule on each pushed KPM report.
  * A match must persist (6 s for RAN-003) before an alarm is raised. Each type clears on its own timer.
  * The alarm carries its problem code, probable causes, the SOP to use and the rule conditions that matched.
  * The NOC agent therefore gets a classified alarm, and the alarm type selects the SOP. It is no longer fixed by `NOC_FAULT_CATEGORY`.
* **Alarm type → counters (correlation)** is used when the NOC agent investigates.
  * The recipe tools `query_rf_status`, `query_performance` and `query_resource_health` no longer return hand-picked counters.
  * They call `catalogue.correlate()` for the active alarm type. It fetches the mapped counters and compares each with its value in the 35 s before the onset. It returns them grouped by role:

    | Role | What the counters show | Tool that returns them |
    |---|---|---|
    | confirm, localise | Interfered PRB ranges, temporal pattern, where the UE is scheduled | `query_rf_status` |
    | impact | SINR, MCS, BLER, throughput, buffer | `query_performance` |
    | rule out | DL quality, UE power headroom, TA, scheduler health | `query_resource_health` |
    | mitigation | Current blocklist | `query_rf_status` |

  * The hand-over to AgentRAN carries that evidence (interfered ranges, temporal pattern, UE share on them). AgentRAN checks it against its own live counters.

Alarm types in the catalogue today:

| Type | Detects | SOP | Can be triggered in this setup |
|---|---|---|---|
| RAN-003 | Narrowband UL interference: ≥ 3 contiguous PRBs with IoT > 12 dB, plus a carrier IoT rise or service impact | `ran_interference_mitigation` | Jammer on a PRB range |
| RAN-004 | Wideband RTWP rise: ≥ 60 % of PRBs above 3 dB IoT and carrier IoT > 3 dB, with no narrowband range | `ran_high_rtwp_resolution` | Jammer over the whole carrier at moderate INR |
| SVC-005 | UL quality degraded without any IoT rise (coverage, UE power, device) | `ran_device_issue_resolution` | Not reproducible over ZMQ (unit tests only) |
| RAN-018 | ≥ 27 UL PRBs blocked for 5 min | `ran_prb_availability_resolution` | A wide or forgotten blocklist |

To add an alarm type, add its rule, SOP and counters to the YAML and add a test case. No code change is needed unless it needs a new feature in `catalogue.features()`.

## The NOC agent's 17 tools

The tool **schemas** are the recipe's own (`prompts/prompt_incident.yaml`). The **answers** are implemented in this demo, in `LiveTools` in `agentran_ocudu/noc_live.py`, with one method `t_<tool>` per tool. A call goes this path:

1. `recipe_tools(capabilities)` loads the schemas. It builds `apply_configuration`'s `config_type` enum and description from the RAN controller's capabilities, which are discovered per incident (below). It also adds a free-text `parameters` argument.
2. `run_noc_session()` sends them to Nemotron.
3. `LiveTools.call()` dispatches each tool call to `t_<tool>`.
4. `demo_server.py` creates `LiveTools` with the incident classifier, the AgentRAN agent and the dashboard event bus.

No tool answer is written by an LLM. Only `apply_configuration` triggers LLM reasoning, and it is AgentRAN's.

### How a tool call gets from the LLM to `noc_live.py`

The LLM never runs a tool. It only writes text naming a tool and its arguments. vLLM turns that text into a structured call and returns it in the HTTP response. Our code then runs the function. vLLM never sees `noc_live.py`, only the JSON schemas.

```
 demo_server.py (our Python process)                     vLLM (container edge_llm, :8000)
 run_noc_session()
   llm.chat(messages, tools)   ── POST /v1/chat/completions ──►  model writes
                                                                 <tool_call><function=query_alarm>...
                                                                 tool-call parser -> JSON
                               ◄── response ──────────────────  {"tool_calls":[{"name":"query_alarm",
                                                                   "arguments":"{...}"}]}
   LiveTools.call("query_alarm", args)        the connector
     getattr(self, "t_query_alarm")           name string -> Python method
     await t_query_alarm(**args)              runs here (incident classifier, shim, catalogue)
   messages.append({"role": "tool", ...})
   llm.chat(messages, tools)   ── next request, whole conversation ──►  ...
```

1. **The model sees schemas, not code.** Every request (`llm.chat()` in `llm.py`) sends the system prompt, the user prompt with the incident and the SOP text, and `tools=[…]`, the 17 JSON schemas. Nemotron's chat template renders the schemas into the prompt. The SOP's "Tools Used: query_alarm()" lines are plain text. The model links them to the schemas **by name only**, so an SOP tool with no schema can't be called.
2. **The model writes a call and stops.** It writes a block such as `<tool_call><function=query_alarm><parameter=site_or_element_id>gNB-OCUDU-01</parameter></function></tool_call>`, then stops generating.
3. **vLLM parses it.** It runs with `--enable-auto-tool-choice --tool-call-parser qwen3_coder` (`scripts/llm.sh`) and returns `tool_calls` with `finish_reason: "tool_calls"`. The `nano_v3` reasoning parser moves the `<think>` text into its own field, which the dashboard shows as the agent's thinking. If the parser misses a call written as text, `core.fallback_tool_calls()` recovers it.
4. **Our loop runs it.** `run_noc_session()` passes each call to `LiveTools.call()`. That maps the name to a method by naming convention: tool `X` → method `t_X`. A name with no method gets "Unknown tool X." The result is appended as a `tool` message, and the next request carries the whole conversation. The model reads the answer and picks the next SOP step, or writes the final summary with a close code.

The name is the only link between the schemas and the code. Schemas come from the recipe (`recipe_tools()`), and implementations are the `t_*` methods. Changing one does not change the other.

Agent frameworks (OpenAI Agents SDK, LangChain, the Anthropic tool runner) keep a `{name: function}` registry and run this same loop for you. It is hand-written here because the schemas come from the recipe. The recipe's own evaluation maps the same names to replay mocks (`scripts/tools.py`), and `LiveTools` is a live replacement behind the same names. AgentRAN does it differently:

* **Its decision** is a JSON block that `llm.last_json_object()` extracts. It does not use native tool calls.
* **Its tools** live in a separate MCP server process (`mcp_ocudu.py`, over stdio), so the name-to-function mapping happens inside that server.

`tool_choice="auto"` lets the model choose freely between calling a tool and answering. The API can also force or restrict the tool per turn. That is the hook a step-enforcing SOP state machine would use.

| Group | Tool | Answer |
|---|---|---|
| **Live + another agent's reasoning** | `apply_configuration` | Hand-over to AgentRAN (see below). It returns the executed blocklist, AgentRAN's reasoning, guardrail notes and the KPIs 8 s after the change |
| **Live** | `query_alarm` | Incident classifier: active alarms, problem code, probable causes, rule evidence |
| | `query_performance` | `catalogue.correlate()`, role *impact* (plus *confirm* if the question is about interference) |
| | `verify_recovery` | New shim snapshot vs the healthy baseline, blocklist, alarm state, SERVICE RESTORED / NOT RECOVERED |
| | `inspect_logs` | Last `[W]`/`[E]` lines of the real `gnb.log` |
| | `create_trouble_ticket` | Real side effect: `state/tickets.jsonl` and a dashboard event |
| **Fixed text + live counters** | `query_rf_status` | Fixed RF-chain health, plus roles *confirm*, *localise* and *mitigation*. This is where the PRBs are localised |
| | `query_resource_health` | Fixed neighbour/interface text, plus live scheduler health and role *rule out* |
| | `run_diagnostics` | Fixed config audit, plus the live UL blocklist from the gNB |
| **Fixed** | `query_external_factors` | No maintenance, weather or outages |
| | `query_topology` | Single cell, no neighbours on the carrier |
| | `query_power_system`, `query_container_status`, `verify_signaling_path`, `test_connectivity` | All healthy |
| | `orchestrate_workload` | Not applicable (bare-metal gNB) |
| | `execute_remote_action` | Always denied: the only write path is `apply_configuration` → AgentRAN |

Live sources: the E2-like shim (`/kpm/snapshot`, `/health`, `/control/blocklist`), `catalogue.correlate()` and the incident classifier.

The fixed answers are always "healthy". They let the agent rule causes out as the SOP asks, but they can never point it to another root cause. `query_external_factors` and `query_topology` also steer it towards an external interferer.

### The hand-over message (NOC → AgentRAN)

The SOP's step 5 only says "apply interference mitigation" with `apply_configuration()`. The recipe leaves `config_type` as free text, so the model used to invent changes nothing could execute, such as "UL power offset −3 dB".

**Capability discovery.** AgentRAN publishes what it can do, and the NOC builds its options from that. This works like an O-RAN A1 policy type, or the RAN function definitions an E2 node announces at setup:

* **The descriptor.** `PRBInterferenceAgent.capabilities()` in `interference_agent.py` lists each action with:
  * its effect, and what the requester provides;
  * its constraints, such as at most 40 % of the PRBs;
  * when it is suited and when not, for example not for a wideband noise rise or an RX path fault;
  * how it is supervised afterwards.

  It is also served at `GET /api/agentran/capabilities`.
* **Per-incident discovery.** At the start of each incident, `run_noc_session()` fetches the descriptor (`LiveTools.capabilities()`). Its actions become the `config_type` enum and the tool description. The NOC page shows the descriptor.
* **Validation.** vLLM does not enforce the enum, so `t_apply_configuration` checks each request against the descriptor. Anything else is answered with "not supported … Nothing was applied" and the capability list. The model can then take another SOP branch.
* **Today's only action** is `ul_prb_blanking`. When the diagnosis does not fit it, the NOC has to recognise that and escalate. The RAN-004 SOP's "adjust receive path gain" step is such a case: the expected result is a ticket, not a blanking.
* **`parameters`** is free text for *why* and *what was observed*. There is no PRB-range argument.

**Who picks the PRBs.** The NOC decides *that* UL PRB blanking is the mitigation and *why*. AgentRAN decides *which* PRBs:

* It takes its own per-PRB snapshot at decision time, so it does not act on the NOC's older reading.
* It applies the guardrails: maximum blocked fraction, and keeping a contiguous segment free for PUSCH.
* It owns the closed loop that later shrinks or releases the blocklist. A range fixed by the NOC would go stale.

No PRB positions reach AgentRAN from the NOC side. This is the usual split between an operations layer that sets intent and a near-real-time controller that picks the parameters.

AgentRAN receives four parts, all placed in its decision prompt (`interference_agent._prompt`). All four pass through `withhold_prb_positions()` in `noc_live.py`, which replaces PRB numbers with `<withheld>` and drops per-PRB profile lines. It keeps levels, widths, temporal patterns and KPIs:

| Part | Written by | Content |
|---|---|---|
| Intent | Fixed text, set in SharedState | "Mitigate the uplink interference reported by the NOC: keep PUSCH off interfered PRBs while maximising usable uplink capacity, and release PRBs once the interference is gone." |
| Request | The NOC LLM's own words | `NOC request on <element_id>: <config_type>. <parameters>` |
| Evidence | Code, from `catalogue.correlate()` | `{alarm, alarm_type, temporal_pattern, ue_on_interfered_pct, verdict}` |
| Findings | The NOC's investigation | Every tool call of this incident before the hand-over, in order, with its arguments and answer (`LiveTools.steps`, `_findings()`). Examples: alarm evidence, RF chain healthy, no neighbours, no external factors, impact counters. Each answer is capped at 1500 characters |

The NOC's study is therefore not wasted. AgentRAN uses it for the *why*: root cause, causes ruled out, persistence and impact. It localises the interfered PRBs from its own live counters and decides which to blank, or keeps the configuration. The AgentRAN page shows the handed-over findings under *NOC investigation handed over*. Afterwards it stays in closed loop, so it releases the PRBs when the interference goes away.

Example from a recorded run made before the enum (`state/noc_runs/INC-LIVE-00002_20261128-201040.json`). The power and MCS values in it were made up by the model. With the enum, `config_type="interference_mitigation"` would now be rejected:

```
NOC calls:  apply_configuration(element_id="gNB-OCUDU-01", config_type="interference_mitigation",
              parameters="UL transmit power offset -3 dB; MCS target adjustment to 12;
                          enable PRB avoidance for interfered range 20-35")
AgentRAN:   UL PRB blocklist set to [[20, 34]]   (power and MCS settings reported as NOT applied)
```

## Requirements

The demo runs on **one Linux host**. It is not a pure-Python package: it drives a patched gNB, the OAI UE, a 5G core in Docker and a local LLM. Plan for half a day to set it up the first time.

### Hardware

| Item | Needed | Tested with |
|---|---|---|
| CPU | 16+ cores (gNB, OAI UE and the ZMQ broker each keep a core busy) | 72-core Arm (Grace), aarch64 |
| RAM | 64 GB+ | 480 GB |
| GPU (for the LLM) | NVIDIA GPU with FP8 support and about 40 GB free for vLLM (H100, GH200, L40S 48 GB). Weights are 30.5 GiB, plus KV cache | GH200 96 GB, `LLM_GPU_MEM=0.45` |
| Disk | about 60 GB (oCUDU + OAI builds, Docker images, model weights) | |
| Radio | None: everything runs over ZMQ | |

No LLM GPU? Point `VLLM_URL` / `VLLM_MODEL` at any OpenAI-compatible server that serves Nemotron-3-Nano with tool calling, and skip `scripts/llm.sh`. Other models work in principle, but prompts and parsers are tuned for Nemotron (`qwen3_coder` tool-call parser, `nano_v3` reasoning parser).

### Software

| Component | Version / note |
|---|---|
| OS | **Ubuntu 22.04** (x86_64 or aarch64). The UE container is `ubuntu:22.04` and runs the `nr-uesoftmodem` built on the host, so the host's library versions must match. |
| Docker | Engine 24+ with Compose v2 (tested 28.4 / v2.39). Your user must be in the `docker` group. Privileged containers must be allowed (the OAI UE needs root, real-time threads and a TUN device in the host network namespace; this is why no `sudo` is needed). |
| NVIDIA Container Toolkit | For `docker run --gpus all` (vLLM) |
| Python | 3.10+, in a venv with `requirements.txt` (default path `~/.venvs/agentran-demo`, or set `PY`) |
| oCUDU gNB | `https://gitlab.com/ocudu/ocudu`, commit **`ea1f0fe`**, plus `ocudu_patches/0001-…patch`. Build with ZeroMQ and plugins enabled. Its own build dependencies apply (cmake, gcc, FFTW, mbedTLS, yaml-cpp, libzmq, …; see oCUDU's README) |
| OAI UE | `https://gitlab.eurecom.fr/oai/openairinterface5g` `develop`, tested at `c8b78200bf` plus commit `ef73d2eff4` from `github.com/HongweiW/openairinterface5g` `develop` (*NR_UE: allow HARQ-ACK to coexist with aperiodic CSI on PUSCH*, not upstream yet; without it the UE can hit an `AssertFatal` because this cell uses aperiodic CSI). Build `nr-uesoftmodem` **and** the ZMQ radio `liboai_zmqdevif.so`, with `-DOAI_ZMQ=ON` |
| Open5GS | Built by Compose from oCUDU's `docker/open5gs` (v2.7.6); nothing to install |
| NOC recipe | `https://github.com/NVIDIA/NeMo-Skills`, `recipes/noc-reasoning-agent`. Only `prompts/prompt_incident.yaml` and `scripts/utils/reasoning_processes.py` are read; nothing is modified |
| LLM weights | `nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B-FP8` from Hugging Face, in a HF cache directory (`LLM_HF_HOME`, default `~/.cache/huggingface`). vLLM image `nvcr.io/nvidia/vllm:25.12.post1-py3` (an NGC login may be needed) |
| AgentRAN | The parent directory of this one (`agents/base_agent.py`, `shared/state.py`); clone the whole repo |

Free ports on the host: 7870 (dashboard), 8000 (vLLM), 8101 (gNB remote control), 8180 (shim), 8190 (interferer), 4000/4001/4101 (ZMQ), 55555/udp (PHY tap). Docker network `10.63.1.0/24` must not collide with an existing one.

### First-time set-up

```bash
# 1. This repo
git clone <this repo> agentran && cd agentran/ocudu_demo
python3 -m venv ~/.venvs/agentran-demo && ~/.venvs/agentran-demo/bin/pip install -r requirements.txt

# 2. Patched oCUDU gNB (default location ~/agentran_demo/ocudu, or set OCUDU_DIR)
git clone https://gitlab.com/ocudu/ocudu ~/agentran_demo/ocudu
cd ~/agentran_demo/ocudu && git checkout ea1f0fe
git apply ~/agentran/ocudu_demo/ocudu_patches/0001-agentran-prb-blocklist-and-interference-tap.patch
cmake -B build -DCMAKE_BUILD_TYPE=Release -DENABLE_ZEROMQ=ON -DENABLE_PLUGINS=ON && cmake --build build -j"$(nproc)"

# 3. OAI UE (default ~/openairinterface5g, or set OAI_DIR). Two build steps: --nrUE does not build the ZMQ radio
git clone -b develop https://github.com/HongweiW/openairinterface5g ~/openairinterface5g   # upstream develop + ef73d2eff4
cd ~/openairinterface5g/cmake_targets && ./build_oai -I && ./build_oai --nrUE --ninja --cmake-opt -DOAI_ZMQ=ON
cd ran_build/build && ninja oai_zmqdevif && ls nr-uesoftmodem liboai_zmqdevif.so

# 4. NOC recipe (read-only; default ~/NeMo-Skills, or set NOC_RECIPE_DIR)
git clone https://github.com/NVIDIA/NeMo-Skills ~/NeMo-Skills

# 5. Model weights into the HF cache (or set LLM_HF_HOME to an existing cache)
huggingface-cli download nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B-FP8

# 6. Paths that differ from the defaults
cp local.env.example local.env && $EDITOR local.env
```

`scripts/demo.sh`, `ran.sh` and `llm.sh` source `local.env` if it exists. Every location (`OCUDU_DIR`, `OAI_DIR`, `NOC_RECIPE_DIR`, `PY`, `LLM_HF_HOME`, `DEMO_LOGS`, `DEMO_STATE`) has a default under `$HOME`; logs and state go to `~/agentran_demo/{logs,state}`.

Checks that need no RAN or GPU: `python -m telemetry.test_catalogue` and `python -m e2.test_spur_guard`.

## Running it

```bash
cd agentran/ocudu_demo
scripts/demo.sh start          # vLLM via scripts/llm.sh (if down), core, gNB, interferer, OAI UE + UL iperf3, shim, dashboard
# browser: http://127.0.0.1:7870   (remote: ssh -L 7870:localhost:7870 <user>@<server>)
```

The first start is slow: Docker builds the Open5GS and UE images, and vLLM loads the model (a few minutes). The OAI UE attaches in about 10-20 s. Then capture the baseline as described in the scenario below.

### The dashboard

The **overview** (`#/`) fits one 1920×1080 screen:

* **Left:** the scenario steps and their controls, plus a one-paragraph story of what is happening right now.
* **Centre:**
  * per-PRB IoT bars, with the UE's PUSCH usage strip underneath;
  * two 3-minute waterfalls on a fixed time axis: IoT, and where the UE is scheduled;
  * the UE's SINR, MCS, BLER and UL throughput over the last 3 minutes, with event markers.
* **Right:** the architecture view, with live state per component and animated messages. Below it is a short "what is happening" list.
* **Bottom:** KPI cards.

Click an agent in the architecture view to open its page:

* **NOC agent** (`#/noc`): the incident, the exact system and user prompts (the recipe prompt with the SOP), every reasoning turn, every tool call with its live answer and which component answered it, the hand-over to AgentRAN, the close code, the session's sequence diagram, and the 17 recipe tools with the ones used highlighted.
* **AgentRAN** (`#/agentran`): the intent, guardrails, MCP tools and system prompt. Every decision cycle is shown as sense → decide (prompt with the live counters, plus the LLM reasoning) → guardrails → act (MCP → shim → `prb_blocklist_set`) → verify (KPIs before and after). It also shows the scheduler's current PRB map and the agent's sequence diagram.
* **Counters & alarms** (`#/catalogue`): the counter catalogue at work.
  * **Classification:** every alarm type's detection rule is evaluated live on the latest pushed KPM report, with each condition's value, and shows whether it is matching, pending (persistence timer) or active.
  * **Correlation:** for the selected alarm type, the counters the NOC tools return, fetched live and grouped by role, with each one marked normal or deviating against the value before the onset.
  * **The catalogue itself:** all counters with their source and the role they play for the selected alarm type, plus a symptom search.
* The **overview** shows the alarm type in the alarm pill and the story text, and has narrowband / wideband jammer presets: the wideband preset (PRB 0-105, INR 8 dB) raises RAN-004 instead of RAN-003. **Random jammer** (step 2) hands the jammer to `random_jammer.py` (see the scenario below). The **NOC page** shows the classified alarm (type, matched rule, probable causes) and the tool answers with deviating counters highlighted. Both the NOC page and the **AgentRAN page** show the evidence handed over with the intent.
* **Message flow** (`#/flow`): one sequence diagram across operator, interferer, gNB, shim, classifier, NOC agent, LLM, AgentRAN and MCP. Click a message to see its payload. Routine closed-loop reads are hidden by default.

### The scenario

1. With the jammer **off**, wait about 30 s and press **Capture baseline**. It learns each PRB's 90th-percentile N+I over the last 30 s, and any PRB more than 10 dB above the carrier median is added to the UE spur PRBs (see the notes). You only need to do this once; it is stored in `$DEMO_STATE/prb_baseline.json`. Recapture it if you change gNB or UE settings, or the UL load.
2. Press **Jammer ON** (default PRB 20-35, INR 25 dB). The scheduler is not interference-aware, so the UE's transport blocks keep spanning PRBs 20-35. As a result, UL SINR drops from about 28 to 12-15 dB, MCS from 28 to 12, BLER rises to about 23%, and UL throughput falls from about 10.5 to 4.7 Mbps. After a 6 s persistence filter the alarm is raised.
3. Press **Run NOC agent**, or tick *auto-run on alarm*. It works through the SOP and calls `apply_configuration`, which hands the job to AgentRAN.
4. AgentRAN blocks PRBs 20-35. The UE is now scheduled on PRBs 36-105 (UL PUSCH must be contiguous, so PRBs 0-19 stay unused too), and the KPIs recover to SINR 27 dB, MCS 28 and BLER 0% (throughput briefly peaks at about 15 Mbps while the iperf3 backlog drains). The jammer is still there, so the alarm drops to MINOR.
5. Press **Jammer OFF**. AgentRAN is now in closed loop. Within about 20-40 s it sees that the blocked PRBs are clean and releases them. The alarm clears and throughput returns to about 10.5 Mbps.

**Random jammer.** Press **Random jammer: ON** in step 2, tick *auto-run NOC agent on alarm* and turn the closed loop on, then leave it running. Every 60-150 s (random) the jammer changes by itself:

| State | Settings | What should follow |
|---|---|---|
| narrowband (50 %) | 6-20 PRBs anywhere, INR 18-30 dB | RAN-003 (MAJOR if the UE's PUSCH is on it, else MINOR) → NOC → AgentRAN blocks the range |
| pulsed (15 %) | the same, 50 % duty cycle | RAN-003, like an intermittent jammer |
| wideband (10 %) | PRB 0-105, INR 6-10 dB | RAN-004 noise rise → NOC files a ticket, AgentRAN has nothing to block |
| off (25 %, and 60 % of the time after a jammer) | jammer off | alarm clears, AgentRAN releases the blocks |

A jammer can also move straight to a new place, so AgentRAN has to release the old range and block the new one. The status next to the button shows the current state and the time to the next change. The chart markers and the message flow label these changes "random jammer". Pressing **Jammer ON/OFF** or **Reset demo** stops random mode. API: `POST /api/interferer/random {"enabled": true, "min_s": 60, "max_s": 150}` (a dwell of at least 20 s).

The UL load is TCP iperf3 at 5 Mbps wall clock (`UL_RATE` in `scripts/ran.sh`). The TDD cell has 3 UL slots in 10, so its UL capacity is about 21 Mbps (106 PRB, MCS 28). When clean, the UE uses about half of it. When jammed, the MCS drop makes it PRB-limited, so throughput really falls. Rates in the KPIs are gNB air-time rates, about twice the wall-clock iperf rate, because ZMQ runs slower than real time.

Unattended: `scripts/scenario_ul_interference.py` (add `--start/--stop/--inr` to move the interferer).
Stop: `scripts/demo.sh stop` (core and vLLM stay up), or `scripts/demo.sh stop all`.

Ports: vLLM 8000, gNB remote control 8101, shim 8180, interferer 8190, dashboard 7870, ZMQ 4000/4001/4101, tap UDP 55555.

## Notes and limitations

* **NOC recipe reuse.** The recipe is read in place from `NOC_RECIPE_DIR`, and nothing in it is modified. Two additions on the demo side:
  * `apply_configuration` gets an optional free-text `parameters` argument.
  * The system prompt asks for a short resolution summary before the close code.

  All 17 tools are answered from live data or simple site facts. Write actions other than configuration through the RAN controller are denied.
* **The counter is computed, not from a vendor OSS.** It is the per-PRB equivalent of the RTWP / "UL interference power per PRB" counters. The values are shown in dBm with a fixed calibration offset (`--cal-dbm` in the shim). The useful quantity is IoT: the rise over the per-PRB clean baseline.
* **UE spurs.** The OAI UE leaks its DC / LO at the carrier centre, PRB 53, about 5 dB above the floor. (The earlier srsUE had static spurs on PRBs 3, 5 and 69-71 that appeared or vanished with the UE's load; a baseline captured at full load missed them, and they later showed up as +25-29 dB "interference", a false RAN-003 alarm and blocked PRBs.) Two guards handle UE spurs:
  * the baseline keeps each PRB's 90th percentile instead of the median, and learns spur PRBs at capture time;
  * `spur_guard()` in the shim caps a spur PRB's IoT at the lower of its nearest non-spur neighbours. A lone spur reads ~0 dB whatever the load does, and a jammer covering a spur PRB keeps it at the jammer level, so the range stays contiguous. The spur PRBs are `--spur-prbs` (default `53`) plus the learned ones, and are listed as `ue_spur_prbs` in the snapshot.

  The cost: under a spur the jammer itself can't be measured. A jammer whose edge is on a spur PRB is localised up to 1 PRB short, which AgentRAN's optional 1-2 guard PRBs cover. The ±2 PRB guard of the DM-RS measurement absorbs the in-band emission.
* **Interference threshold.** A PRB counts as interfered when its IoT is above 12 dB. That threshold is used in the incident classifier, in AgentRAN and in the NOC tools. With the DM-RS-based measurement, PRBs outside the jammer stay within a few dB, and the edge PRB next to the jammer reaches about +8 dB. The jammer itself is at about +25 dB. The old ~10 dB "secondary rise" near PRB 40-46 turned out to be UE emission next to its allocation, and it is gone with the new measurement.
* **ZMQ runs slower than real time** (about 0.65× idle, 0.45× under load): the gNB, the interferer and the UE exchange IQ in lockstep. The gNB's counters are in air-interface time; iperf3 and the dashboard clock are wall-clock time.
* **LLM start-up.** `scripts/llm.sh` starts vLLM in a container named `edge_llm` with 45 % of GPU memory (`LLM_GPU_MEM`), 32k context and prefix caching. If something else already serves port 8000 it leaves it alone. It does not use the recipe's `serve_nemotron_vllm.sh`: that script sets `VLLM_USE_FLASHINFER_MOE_FP8=1`, which on an SM90 GPU (no TRT-LLM MoE backend) spends about 30 minutes JIT-compiling FlashInfer MoE kernels before the server starts.
* **Why TDD n41, and the OAI UE settings it needs.** Each of these cost a debug cycle when the demo moved from srsUE to the OAI UE (2026-12-03):
  * *FDD does not attach.* Over ZMQ the OAI UE loops on Msg3 on an FDD cell (a +816 Hz UL CFO from its UL phase compensation, exposed by the separate UL and DL carriers). On TDD, UL and DL share one carrier and the CFO is 0 Hz. Band n41 at 15 kHz SCS keeps the old cell's 106 PRBs and 23.04 MS/s, so the interferer, PHY tap, shim and dashboard did not change.
  * *PRACH must be a long format.* oCUDU's default TDD PRACH (`prach_config_index` 159, short format B4) is never detected from the OAI UE at 15 kHz with three-quarter sampling (`-E`). Index 7 (format 0, subframe 9, every frame) is detected at a metric of about 25.
  * *DM-RS must be explicit.* Without `dmrs_additional_position: 2` for PUSCH (and PDSCH), the UE and the gNB disagree on the DM-RS symbols, compute different TBS, and every PUSCH after Msg3 fails CRC (RRC Setup times out).
  * *Other OAI settings,* from the proven 100 MHz OAI set-up: gNB `tx_gain: -30` (the cf32 DL otherwise saturates the UE's int16 demodulator), aperiodic CSI, PDSCH rank 1, UCI beta offsets, and an absolute `--uecap_file` path.
  * *Noise floor.* The OAI UE transmits about 30 dB lower than srsUE did. The interferer's floor is -68 dBFS (≈25-28 dB PUSCH SNR) and the PHY tap's `cal_db=9` keeps the clean floor at about -118 dBm/PRB. At the srsUE-era -35 dBFS the UE's PRACH was buried under the noise, and the gNB only saw false preamble detections.
  * *Restart the chain as a whole.* The ZMQ lockstep cannot recover if only the UE restarts: `scripts/ran.sh stop && scripts/ran.sh start`.
  * *TCP only.* UDP iperf3 fails in its control handshake over this link; the demo's load is TCP.
  * The OAI UE logs `Need to implement delta_TC for band 41` on every PUSCH; it is harmless (delta_TC is taken as 0).
    `docker/ue_entrypoint.sh` filters it (and the per-slot `TRS estimated CFO` lines) out and keeps one CSI
    SINR/CQI line per second, so `docker logs agentran_ue` drops from ~280 to ~2 lines/s while keeping the MAC stats
    (HARQ rounds, code rate, RBs), RRC/NAS and all warnings. `UE_LOG_FILTER=0` shows the raw output; the container
    log is capped at 3 x 50 MB.
* **Open5GS config is trimmed.** The fresh clone's `open5gs-5gc.yml` advertises extra TACs and S-NSSAIs, and the earlier srsUE could not unpack the resulting Registration Accept. `configs/open5gs-5gc.yml` is trimmed to TAC 7 / SST 1. The DNN is `internet`.
