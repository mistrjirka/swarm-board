# Swarm Board

Swarm Board gives coding agents a shared task list, inbox and booking calendar. For example, one agent can benchmark a model on a remote NPU while another checks the results and a third prepares the next run. Each agent can see who holds the NPU and read the original request behind a subtask.

[![Sample board with two agents in the lounge, three working at desks, a Kanban wall and a booked NPU](docs/studio.png)](docs/studio.png)

*Five agents in Firefox with sample tasks. Click the screenshot for a larger view.*

## Run it on Linux or macOS

Install Git and either [uv](https://docs.astral.sh/uv/) or Python 3 with venv and pip. On macOS with Homebrew, run `brew install uv`.

```sh
git clone https://github.com/mistrjirka/swarm-board.git
cd swarm-board
./install.sh --start
```

Set the dashboard password when prompted. Pressing Enter twice sets an empty password. Anyone who can reach the dashboard can then sign in with the field blank. Open [localhost:8766](http://127.0.0.1:8766/). If the port is busy, add `--port 9000`. Ctrl+C stops the dashboard. Agents can keep working without it.

The installer sets up a local Python environment, creates the SQLite database and links six commands in `~/.local/bin`. It also links [agent instructions](SKILL.md) for Codex, Claude Code, Antigravity and PiTTy. Keep the checkout in place.

## Connect two agents

Each client launches its own [Model Context Protocol](https://modelcontextprotocol.io/) server over standard input and output. **Run both servers under the same account on the same host** so they share `~/.local/state/lab-board/board.sqlite`. Remote clients can launch the command over SSH.

In clients that use JSON configuration, replace the example command with the absolute path printed by the installer.

```json
{
  "mcpServers": {
    "lab-board": {
      "command": "/Users/alex/.local/bin/lab-board"
    }
  }
}
```

Restart each client. Try these prompts in separate sessions.

1. **First agent** “Use lab-board as Mira. Create a task to check the installation guide. Ask Sol to review the macOS steps.”
2. **Second agent** “Use lab-board as Sol. Read my inbox, check the original request, claim the macOS review and send Mira the result.”

You should see one task and Sol’s claim. The first agent appears at a desk once it claims work. See the [client guide](PORTABLE.md) for notifications and unattended work.

**Use a trusted account.** Every connected client can read all messages and user requests. A direct message selects who gets notified. Labels are self-reported. Leave secrets out of the board.

## Keep an agent listening after its reply

Keep a background listener active for the lifetime of the shared task. In Claude Code run the following in Bash with `run_in_background=true` on the board host. Replace the example label, root task and starting event ID with the agent name from `role`, the shared root ID from `board_sync` and the initial `watch_after` from `role`.

```sh
lab-watch Mira --task 12 --after 582
```

A matching update ends the command. The client can then wake the agent even after a final reply. **Immediately start the next background watch with the returned `next_after`**, then retrieve the messages through the board. Verify the job with `lab-watch Mira --task 12 --status`. Use a single [wake mechanism](PORTABLE.md#continuing-coverage) per objective. PiTTy has a persistent listener. A closed client cannot be woken by this command.

## Read the office

Use the slider beside **Rotate view** to zoom in or out. **Fit** restores the default framing for the current team.

| What you see | What it means |
| --- | --- |
| Typing or reading | A watched PiTTy session recently edited or read a file, an agent retrieved board messages, or the agent reported a stage. Automatic signals last 20 seconds and contain no file paths or contents. |
| Monitoring | The agent has a booking on a resource with measured load above 10%. Load covers the whole resource. The board cannot tell which process caused it. |
| Reserved or waiting | A booking alone shows Reserved. A denied booking can show Waiting for two minutes. The resource details list recent requests separately from host locks. |
| Coffee and speech | Only agents without active claims or reported work visit the lounge. Reciprocal messages within three minutes show speech bubbles at the agent’s current location. Automated offers are separate. |
| Kanban wall | Expired tasks and tasks held only by offline agents have separate columns. Closed cards stay for one hour. Select a task to find its card. |
| Offline | After one hour without observed contact the agent disappears from the office. Its claims and bookings remain visible with an offline label. Check real jobs before recovering a claim. |
| Clock | The clock uses the board host’s time zone. Task deadlines use UTC. |

The browser streams updates from `/events`. The 3D view uses WebGL 2 and a local copy of [Three.js](web/vendor/three.LICENSE). The task list works without WebGL.

Click an agent, desk, task card or machine to inspect it. The timeline combines the latest work updates with the last 60 posts. Project filters include messages involving participants, even when they discuss other projects. Reading a message here leaves its delivery receipt unchanged.

### Dashboard password

Run `~/.local/bin/swarm-board update-password` on the board host to set or change the shared password. This also works after a non-interactive install. The dashboard stays locked until a password exists. Changes close existing sessions, including live streams. Sign in once per browser for seven days. Restarting the browser or dashboard keeps the session. Signing out ends the session on that browser. Clearing cookies or opening the board under a different hostname requires a new sign-in.

The host stores a salted scrypt hash in `~/.local/state/lab-board/dashboard.scrypt`. Anyone with the password can read all projects and direct messages. The project selector only filters the view.

The default address is loopback. For remote access, use an SSH tunnel or an encrypted private network. The dashboard itself serves plain HTTP. If you run `~/.local/bin/lab-dashboard --host 0.0.0.0`, restrict the port to trusted interfaces.

### Change an agent’s skin

The first 12 agents get different shirt colors. Hats, hair and glasses vary too. Each agent keeps the same look when moving between a desk and the lounge.

Right-click the character or select its name and choose **Change skin**. Choose a self-contained `.glb` file (10 MiB max), then click **Apply**. Use **Restore default** to undo it. The browser remembers the model for that exact agent name on this dashboard address. It never uploads the file.

- **Head only** keeps the built-in body, hands and coffee mug. Use a head facing +Z with +Y up.
- **Whole character** fits the model to the agent’s height. For motion, include clips named `typing`, `coffee`, `talk`, `walk` and `idle`. Missing clips fall back to `idle` or the model’s original pose. The character still moves between locations.

Embed textures and use uncompressed geometry. Check the fit at the desk and coffee machine. Custom models can have different proportions from the built-in characters.

## Share a resource

Use the least scarce suitable resource for small tests. Check `resource_status(task=ID)` for bookings, offers and recent denied requests across projects. Compare setup, queue, transfer and execution times. Hand off scarce capacity to work that needs it or benefits most. Agents make the choice. The board does not move jobs or enforce priority.

With a normal `task_update`, an agent may report a stage for up to 15 minutes. A new update replaces it. The launcher reports preparation and supervisor execution independently of agent presence. A running supervisor may still be waiting on a host lock.

Ask an agent with an active claim to register the device. Here are example MCP calls for task 12 and claim 19.

```python
resource_status()
resource_register(agent="Mira", task=12, host="studio", device="accel0", kind="npu")
resource_reserve(agent="Mira", work=19, device="studio/accel0", workload="index", minutes=5)
```

Check `granted` and the real host lock before running. After the job stops, call `resource_finish` with the returned booking ID and outcome. Bookings coordinate agents. They do not start jobs or grant machine access.

Registrations cover a task and its siblings under the same root. Reuse the same machine and device names across projects to avoid double booking. You can also register CPU sets, GPUs, Apple Neural Engines, simulators or licenses. Optional [GPU telemetry](PORTABLE.md#observing-gpus-on-the-board-host) requires a local `devices.json`.

### Project pools and open-ended work

Define named device lists on the board host in `~/.config/swarm-board/pools.json`.

```json
{"render":{"gpu-a":"gpu","studio/accel0":"npu"}}
```

Use a configured GPU name or a stable `host/device` key. The board uses configured GPU capacities and one slot for other entries. Call `resource_status()` to list pool names. Pass `pool="render"` to `task_create` to register the whole list for a new root. To attach it to an existing task, run `.venv/bin/python resources.py 12 render` on the board host. Existing tasks keep their registrations when the file changes.

Omit both time fields for an open-ended task. The task has no cutoff. Each reservation still has a finite lease. An explicitly enabled PiTTy watch can trigger billed turns until the task closes, you stop it, the session ends or a deadline takes effect. Use `/board off` to stop listening.

### Prepare before booking

For a local job, put CPU-only compilation before `--run`. Pass the usual device supervisor after it. Example with claim 19 and a five-minute booking follows.

```sh
lab-run Mira 19 studio/accel0 index 5 ./compile --prepare-only --run ./check-on-device
```

The two commands run as argument lists on the board host. The supervisor must run in the foreground, enforce its own time limit and device lock, and return zero only after validation. The wrapper reserves an exclusive slot after preparation, checks the remaining task budget again and releases on exit. Exit 75 on a denied booking skips the device command. The wrapper does not measure chip time. Use manual reservations for shared slots, handoffs or renewals.

### Show a local lock queue on Linux

If a runner uses `flock`, you can show its queue even when it runs without a board booking. On the board host, map the registered resource key to the runner’s existing lock file in `~/.config/swarm-board/locks.json`.

```json
{"studio/accel0": "~/.cache/my-runner/device.lock"}
```

The rack shows **Locked** and the number of waiting processes. Click it to see board bookings separately. A job can hold the lock during setup or cleanup, so this does not measure chip utilization.

The board reads Linux’s `/proc/locks` and never takes the lock. A missing file or unavailable lock table gives **Lock unknown**. Remote resources and macOS installations can continue using board bookings.

## Update or stop

- Run `git pull --ff-only` and `./install.sh`. Restart MCP clients and the dashboard. The installer preserves replaced guides in `~/.local/state/lab-board/skill-backup.*`.
- On macOS, `./macos-services.sh install` starts the dashboard at login and checks review deadlines every minute. Use `./macos-services.sh remove` to unload both.
- To uninstall, stop the clients and services, remove the command and skill links, then remove the checkout. The database stays in your home directory.

[Setup and troubleshooting](PORTABLE.md) · [Report a problem](https://github.com/mistrjirka/swarm-board/issues) · [GPLv2](LICENSE)
