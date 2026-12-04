#!/bin/bash
# Runs the OAI SA UE (nr-uesoftmodem) over ZMQ against the demo gNB (TDD n41, 20 MHz, 15 kHz SCS, 106 PRB).
# The container uses the host network namespace, so the UE's tunnel oaitun_ue1 (10.45.1.2) appears on the host;
# OAI adds a source-based route for it. Traffic is started separately with `docker exec` (scripts/ran.sh).
#
# Cell/RF settings must match configs/gnb_zmq_tdd_n41_20mhz.yml:
#   -r 106 --numerology 0   20 MHz at 15 kHz SCS
#   --band 41 -C            DL centre = dl_arfcn 520002 = 2600.01 MHz (the TDD pattern is read from SIB1)
#   --ssb                   SSB start subcarrier from point A, in 15 kHz subcarriers:
#                           (offsetToPointA_RB * 12 + k_SSB) from the gNB log "SSB derived parameters": 6*12+0 = 72
#   -E                      three-quarter sampling = 23.04 MS/s, as the gNB's ru_sdr srate
#   --uecap_file            absolute path; with the relative default the UE asserts max_mimo_layers > 0 after attach
#
# Log volume: at info level the UE prints ~280 lines/s, which grows the container log by ~0.5 GB/day. A log level
# cannot fix this: the spam (NR_MAC "Need to implement delta_TC for band 41", logged as an *error* for every UL
# power computation on n41) shares its component with the MAC counters (NR_MAC info), and the per-slot TRS CFO
# lines share NR_PHY info with the CSI SINR/CQI reports. So the output goes through a line filter that keeps
# every counter, at about 2 lines/s:
#   dropped     delta_TC (no information), TRS estimated CFO (always 0 Hz over ZMQ)
#   rate-limit  CSI report "RI = .. SINR = .. dB, CQI = .." -> the first one in each second
#   kept        everything else, incl. the periodic MAC stats block (bad DCI, DL/UL HARQ rounds, code rate, RBs),
#               RRC/NAS/attach messages and all warnings/errors
# UE_LOG_FILTER=0 shows the raw output.
set -e
OAI_BUILD=${OAI_DIR}/cmake_targets/ran_build/build
cd /logs   # nr-uesoftmodem writes its stats files (nrL1_UE_stats-*.log) into the working directory
if [ "${UE_LOG_FILTER:-1}" != 0 ]; then
  # process substitution, so that nr-uesoftmodem stays PID 1 (exec below) and gets docker's SIGTERM itself
  exec > >(mawk -W interactive '
    /Need to implement delta_TC/ || /TRS estimated CFO/ { next }
    /SINR = .* dB, CQI = / { s = int($1); if (s == last_csi) next; last_csi = s }
    { print }') 2>&1
fi
exec env LD_LIBRARY_PATH="$OAI_BUILD" "$OAI_BUILD/nr-uesoftmodem" -O /configs/oai_ue.conf \
  --uecap_file "$OAI_DIR/targets/PROJECTS/GENERIC-NR-5GC/CONF/uecap_ports1.xml" \
  -r 106 --numerology 0 --band 41 -C "${UE_DL_HZ:-2600010000}" --ssb "${UE_SSB:-72}" -E \
  --log_config.global_log_options level,nocolor,time \
  "$@"
