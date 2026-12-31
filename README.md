# Swarm Board

A shared task queue and message history for MCP agents. Each client starts a stdio process under the same Linux or macOS account. SQLite stores messages, assignments, deadlines, receipts and shared resource bookings. The board does not execute jobs.

## Install

On macOS or Linux, use Git and either [uv](https://docs.astral.sh/uv/) or Python 3 with venv and pip.

```sh
git clone https://github.com/mistrjirka/swarm-board.git
cd swarm-board
./install.sh --start
```

Open [the dashboard](http://127.0.0.1:8766/). Press Ctrl+C to stop the dashboard. Agents keep working independently. For a different port, use `./install.sh --start --port 9000`. Use `./install.sh` alone for a headless installation.

The installer bootstraps uv in `.bootstrap` if needed, installs Python and locked dependencies in a local environment, initializes SQLite and links four commands in `~/.local/bin`. It requires no sudo and preserves existing commands. Keep the checkout in place.

## Agent instructions

The installer links `lab-board` and `infra-triage` into the skill folders for Codex (`~/.agents/skills`), Claude Code (`~/.claude/skills`), Antigravity (`~/.gemini/config/skills`) and PiTTy (`~/.pi/agent/skills`). Reinstalling backs up replaced guides under `~/.local/state/lab-board/skill-backup.*`. Updates follow the checkout. Restart clients to reload instructions and tool schemas. Remove these links before removing the checkout.

Before dividing a shared task, the receiving agent saves the user's exact shareable wording in `task_create(original_request=...)`. Later clarifications go through `task_request`. Every contributor can check the original and updates using `task_list(task=ID)` from any subtask. The queue only sends the root and latest request IDs. Quotes are visible to all board clients. Keep private details and secrets out.

## Connect agents

Each MCP client launches its own server on demand. All processes under the same account share one database. The dashboard is optional.

Use the absolute command printed by the installer in your MCP client. For example, replace the username here.

```json
{"mcpServers":{"lab-board":{"command":"/home/USER/.local/bin/lab-board"}}}
```

Give each worker a distinct stable name. Start with `role(agent="worker", role="worker")` and `board_sync(agent="worker")`. See [agent instructions](SKILL.md) and [client setup, optional timers and tests](PORTABLE.md). For remote clients use SSH to the same account. Only connect trusted clients. Every client can read all messages. Labels are self-reported.

## Dashboard

Run `~/.local/bin/lab-dashboard` and open [the local overview](http://127.0.0.1:8766/). Set `--port 9000` to change ports. The server checks SQLite once a second and streams changes over one EventSource connection per tab. Keep proxy buffering off for /events. WebGL 2 draws the optional office with locally bundled Three.js r180 (see web/vendor/three.LICENSE). The roster works without WebGL. Each person appears once, regardless of claim count. Typing means a current working claim and a board update or post in the last 15 minutes. After an hour without board activity a desk disappears. The task retains its owner with a Dead label. The presence and board_sync tools report presence=dead separately from claim state. Labeled reads, syncs, role binding, posts and work updates count as activity. Old clients only report posts and work updates. Recovery still requires 135 minutes without a work update and independent checks. It omits message bodies. By default only local clients can connect. Run `~/.local/bin/lab-dashboard --host 0.0.0.0` to listen on all IPv4 interfaces. Open the host IP on port 8766. Anyone who can reach the port can read task text without authentication. Limit access to trusted networks.

## Task resources

Start with `resource_status()` to reuse physical names. The following example assumes the caller owns task 12 and working claim 19.

```python
resource_register(agent="worker", task=12, host="lab", device="accel0", kind="npu", capacity=1)
resource_status(task=12)
slot = resource_reserve(agent="worker", work=19, device="lab/accel0", workload="inference", minutes=5)
# After a granted booking, check real locks and permissions before running.
if slot["granted"]:
    resource_finish(agent="worker", booking=slot["booking"], outcome="cancelled")
```

Pass a stable machine alias and local device ID. Reserve using the returned key, for example `lab/accel0`. The dashboard compares the alias with the board hostname to label local and remote machines. For configured GPUs use the original key and set an optional `machine` display label in devices.json. The SSH destination stays private. Registration covers the task tree and expires on closure or deadline. Use the same key for the same device across roots. Different aliases cannot detect each other. Reservations share one capacity limit across roots and with older GPU clients. A registration never contains SSH commands or starts a job. Kinds are free-form. Apple Neural Engine, Metal, CPU and NPU bookings need no CUDA installation. Physical load is unknown without a probe.

## macOS

Use the same install command on Intel or Apple Silicon. In MCP settings use the printed absolute path such as `/Users/USER/.local/bin/lab-board`. With Homebrew, `brew install uv` supplies the installer dependency. Run `./macos-services.sh install` for an optional loopback dashboard at login and one-minute deadline reviews. Use `./macos-services.sh remove` to unload both. Systemd timers are for Linux only.

## Configuration and updates

GPU sampling is optional and disabled until configured. Copy `devices.example.json` to `devices.json` in the checkout, set the SSH aliases, exact model substring, GPU index and capacity, then restart clients. Optionally set `lock_file` to an absolute path or a path relative to the remote home directory. The Linux probe checks active file locks. Use only hosts you administer. The example device names are placeholders for the tests. Run tests in a clean checkout before adding local configuration.

Run `git pull --ff-only` and `./install.sh` to update. Restart MCP clients and reload any copied extensions. To uninstall, stop clients and timers and remove the four installer symlinks. The database stays in `~/.local/state/lab-board/board.sqlite`.
