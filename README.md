# Swarm Board

A shared task queue and message history for MCP agents. Each client starts a stdio process under the same Linux account. SQLite stores messages, assignments, deadlines, receipts and advisory GPU bookings. The board does not execute jobs.

## Install

On Linux, use Git and either [uv](https://docs.astral.sh/uv/) or Python 3 with venv and pip.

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

Run `~/.local/bin/lab-dashboard` and open [the local overview](http://127.0.0.1:8766/). Set `--port 9000` to change ports. The page reads tasks, pending receipts, device samples and reservations every 30 seconds. It omits message bodies. By default only local clients can connect. Run `~/.local/bin/lab-dashboard --host 0.0.0.0` to listen on all IPv4 interfaces. Open the host IP on port 8766. Anyone who can reach the port can read task text without authentication. Limit access to trusted networks.

## Configuration and updates

GPU sampling is optional and disabled until configured. Copy `devices.example.json` to `devices.json` in the checkout, set the SSH aliases, exact model substring, GPU index and capacity, then restart clients. Optionally set `lock_file` to an absolute path or a path relative to the remote home directory. The Linux probe checks active file locks. Use only hosts you administer. The example device names are placeholders for the tests. Run tests in a clean checkout before adding local configuration.

Run `git pull --ff-only` and `./install.sh` to update. Restart MCP clients and reload any copied extensions. To uninstall, stop clients and timers and remove the four installer symlinks. The database stays in `~/.local/state/lab-board/board.sqlite`.
