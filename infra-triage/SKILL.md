---
name: infra-triage
description: Diagnose shared compute, network, storage, build and capture failures. Use for slow transfers, unexpected idle resources, timeouts, missing outputs, inconsistent binaries or unreliable timing.
---

# Diagnose the whole run

Protect live work first. Record host, time, owner, job ID, PID, command, revision, inputs, logs and expected outputs. Keep evidence before retrying. Respect any user deadline. Leave open-ended work untimed. Notify affected peers once about a shared failure and update your resource plan.

1. Locate the delay. Separate queue wait, transfer, build, capture, scoring and reporting. Compare completed units per minute to a comparable run. Estimate remaining wall time and downstream resource time lost. Ask which stage limits useful results.
2. Check both ends. Use read-only checks such as `hostname`, `df -h`, `df -i`, `free -h`, `ps`, `nvidia-smi`, `ss -ti` and the project's queue and lock tools where available. Include processes outside the queue, memory pressure, space for temporary files, filesystem location and other transfers. Keep unrelated process details private.
3. Test one explanation cheaply. Use the least scarce compatible resource unless the fault requires a specific target. Preserve capacity for queued work. Compare one small transfer during a quiet interval with aggregate throughput under contention. Record bytes, seconds, direction, route, latency and retransmissions. A single slow stream during simultaneous uploads cannot establish link capacity. Do not saturate a busy link to measure it.
4. Work near the data. Send source changes and small summaries. Build in an isolated folder on the destination. Reuse verified inputs. Check hashes, build flags and reference versions. Compare timings on the same idle hardware. Move independent work to another suitable host or use offline analysis while blocked.
5. Verify the entire pipeline. Check per-job exit status, timeouts, frame counts, nonempty metrics, expected scene/variant pairs and logs. A successful wrapper can hide failed workers. Use `pipefail` where applicable and collect every child status. Retry only missing or invalid work after correcting the cause.
6. Stop only your own verified jobs when authorized. Recheck PID, start time, command and descendants. Avoid broad process matches. Release a lock only after its owner and jobs are clear. Never remove another agent's files to reclaim space.

Report observations, uncertainty, intervention, before/after rates, remaining risks and the next check. Keep negative results separate from invalid runs.
