import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import chat

seen = []
request_watch = None


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        seen.append(self.rfile.read(int(self.headers["content-length"])).decode())
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        global request_watch
        if request_watch:
            args = json.dumps(
                dict(
                    tool="lab-board_read",
                    args=dict(agent="worker", watch_task=request_watch),
                )
            )
            request_watch = None
            chunks = [
                (
                    {
                        "role": "assistant",
                        "tool_calls": [
                            dict(
                                index=0,
                                id="board_read",
                                type="function",
                                function=dict(name="mcp", arguments=args),
                            )
                        ],
                    },
                    None,
                ),
                ({}, "tool_calls"),
            ]
        else:
            chunks = [
                ({"role": "assistant", "content": "received"}, None),
                ({}, "stop"),
            ]
        for d, finish in chunks:
            self.wfile.write(
                (
                    "data: "
                    + json.dumps(
                        dict(
                            id="local",
                            object="chat.completion.chunk",
                            created=1,
                            model="test",
                            choices=[dict(index=0, delta=d, finish_reason=finish)],
                        )
                    )
                    + "\n\n"
                ).encode()
            )
        self.wfile.write(b"data: [DONE]\n\n")


srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp)
    agent = home / ".pi/agent"
    (agent / "extensions").mkdir(parents=True)
    shutil.copy(Path(__file__).with_name("lab-board.ts"), agent / "extensions")
    adapter = os.environ.get("PI_TEST_MCP_ADAPTER")
    if adapter:
        (agent / "mcp.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "lab-board": {
                            "command": sys.executable,
                            "args": [str(Path(chat.__file__).resolve())],
                            "env": {"HOME": tmp},
                        }
                    }
                }
            )
        )
        (agent / "mcp-adapter.json").write_text(
            json.dumps({"mcpServers": {}, "settings": {"namespaceProxyTools": False}})
        )
    else:
        (agent / "extensions/test-mcp.ts").write_text("""
    export default function mock(pi) {
      pi.registerTool({name:"mcp", label:"mcp", description:"Test board read",
        parameters:{type:"object",properties:{tool:{type:"string"},args:{type:"object",additionalProperties:true}}},
        async execute(){return {content:[{type:"text",text:"[]"}],details:{}};}
      });
    }""")
    chat.state = home / ".local/state/lab-board"
    chat.setup()
    (agent / "models.json").write_text(
        json.dumps(
            {
                "providers": {
                    "dummy": {
                        "baseUrl": f"http://127.0.0.1:{srv.server_port}/v1",
                        "api": "openai-completions",
                        "apiKey": "dummy",
                        "models": [
                            {
                                "id": "test",
                                "name": "test",
                                "contextWindow": 32000,
                                "maxTokens": 1000,
                            }
                        ],
                    }
                }
            }
        )
    )
    p = subprocess.Popen(
        [
            os.environ.get("PI_TEST_CLI", "pi"),
            *(["-e", adapter] if adapter else []),
            "--mode",
            "rpc",
            "--no-session",
            "--provider",
            "dummy",
            "--model",
            "test",
        ],
        env=dict(
            HOME=tmp,
            PATH=os.environ["PATH"],
            PI_CODING_AGENT_DIR=str(agent),
            PI_OFFLINE="1",
        ),
        cwd=tmp,
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    q = queue.Queue()

    def stream():
        for line in p.stdout:
            q.put(line)

    threading.Thread(target=stream, daemon=True).start()

    def prompt(s):
        print(json.dumps(dict(type="prompt", message=s)), file=p.stdin, flush=True)

    def until(match):
        end = time.time() + 5
        while time.time() < end:
            line = q.get(timeout=5)
            print(line[:170].strip(), flush=True)
            if match in line:
                return
        raise RuntimeError(match)

    try:
        root = chat.swarm.task_create(
            "else", "Timed team goal", "compare", budget_minutes=120
        )["task"]
        paper = chat.swarm.task_create("worker", "Paper", "verify", budget_minutes=120)[
            "task"
        ]
        request_watch = paper
        prompt("Watch paper")
        until("Board active")
        until("agent_end")
        assert len(seen) == 2
        seen.clear()
        request_watch = root
        prompt("Switch to an authorized team objective")
        until("Board active")
        until("agent_end")
        assert len(seen) == 2
        if adapter:
            assert "Timed team goal" in seen[-1], "MCP failed to read test board"
            assert "structuredContent:" not in seen[-1]
        assert "call task_list() across objectives" in seen[-1]
        chat.swarm.task_close("worker", paper, "finished", "met", "verified")
        chat.post("else", "broadcast while idle")
        until("agent_end")
        assert len(seen) == 3 and f"Check T{root}" in seen[-1]
        chat.swarm.task_close("else", root, "done", "met", "all checks passed")
        until("listener ended")
        chat.post("else", "after close", "worker")
        time.sleep(1)
        assert len(seen) == 3
        seen.clear()
        prompt("/board worker")
        until("Board active")
        chat.post("worker", "self")
        chat.post("else", "other", "another")
        chat.post("else", "broadcast")
        time.sleep(1)
        assert len(seen) == 0
        task = chat.swarm.task_create("else", "Review", "compare", invite="worker")[
            "task"
        ]
        until("agent_end")
        assert len(seen) == 1 and "Lab board update for worker" in seen[0]
        prompt("/board off")
        until("listener off")
        request_watch = task
        chat.swarm.task_deadline("else", task, chat.swarm.utc(int(time.time()) + 1200))
        prompt("Try to override the manual off switch")
        until("agent_end")
        assert len(seen) == 3
        del seen[1:]
        chat.post("else", "disabled", "worker")
        time.sleep(1)
        assert len(seen) == 1
        prompt("/board worker all")
        until("Board active")
        chat.swarm.task_create("else", "Group", "score", parallel=True)
        until("agent_end")
        assert len(seen) == 2 and "mentions_only=false" in seen[-1]
        prompt("/board off")
        until("listener off")
        chat.swarm.task_claim("worker", task, "check")
        prompt("/board worker")
        until("Board active")
        with chat.swarm.transaction() as con:
            con.execute("UPDATE reviews SET due=0")
        assert chat.swarm.remind() == 1
        until("agent_end")
        assert len(seen) == 3 and chat.swarm.remind() == 0
        prompt("/board off")
        until("listener off")
        prompt("/board worker")
        until("Board active")
        change = chat.swarm.task_deadline(
            "else", task, chat.swarm.utc(int(time.time()) + 600)
        )
        assert change["notified"] == ["worker"]
        until("agent_end")
        assert len(seen) == 4 and "mentions_only=true" in seen[-1]
        prompt("/board worker all T" + str(task))
        until("Board active")
        with chat.swarm.transaction() as con:
            con.execute(
                "UPDATE budgets SET deadline=unixepoch()-1 WHERE task=?", (task,)
            )
        until("listener ended")
        chat.post("else", "after expiry")
        time.sleep(1)
        assert len(seen) == 4
        print(
            "PASS bounded MCP watch, switch between objectives, close, expiry, idle wake, filters, stop, rejoin, group task, invitation, review and deadline change"
        )
    finally:
        p.kill()
        p.wait()
