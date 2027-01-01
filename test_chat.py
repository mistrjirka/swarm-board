import json
import os
import select
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import ExitStack, closing
from pathlib import Path

with tempfile.TemporaryDirectory() as home, ExitStack() as stack:

    def start(*args):
        p = subprocess.Popen(
            [sys.executable, "chat.py", *args],
            env=dict(os.environ, HOME=home, LAB_BOARD_DEVICES="devices.example.json"),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        stack.callback(p.wait)
        stack.callback(p.kill)
        return p

    def receive(p):
        assert select.select([p.stdout], [], [], 6)[0], "timeout"
        return json.loads(p.stdout.readline())

    def send(p, method, params, i=1):
        data = dict(jsonrpc="2.0", method=method, params=params)
        if i:
            data["id"] = i
        print(json.dumps(data), file=p.stdin, flush=True)

    def init(*args):
        p = start(*args)
        send(
            p,
            "initialize",
            dict(
                protocolVersion="2025-06-18",
                capabilities={},
                clientInfo=dict(name="test", version="1"),
            ),
        )
        caps = receive(p)["result"]["capabilities"]
        assert ("claude/channel" in (caps.get("experimental") or {})) == bool(args)
        send(p, "notifications/initialized", {}, 0)
        send(p, "tools/list", {}, 2)
        assert {x["name"] for x in receive(p)["result"]["tools"]} == {
            "post",
            "read",
            "task_create",
            "task_request",
            "task_deadline",
            "task_list",
            "task_claim",
            "task_update",
            "task_close",
            "review",
            "presence",
            "board_sync",
            "role",
            "diagnosis",
            "resource_register",
            "resource_status",
            "resource_reserve",
            "resource_finish",
            "resource_handoff",
            "gpu_status",
            "gpu_reserve",
            "gpu_finish",
            "gpu_handoff",
        }
        return p

    def call(p, name, **kwargs):
        send(p, "tools/call", dict(name=name, arguments=kwargs), 3)
        r = receive(p)["result"]
        assert not r.get("isError"), r
        return r["structuredContent"]["result"]

    def result(p, name, **kwargs):
        send(p, "tools/call", dict(name=name, arguments=kwargs), 4)
        r = receive(p)["result"]
        assert not r.get("isError"), r
        return r["structuredContent"]

    # Emulate historical rows before setup, then an old client writing after setup.
    path = Path(home) / ".local/state/lab-board/board.sqlite"
    path.parent.mkdir(parents=True)
    c = stack.enter_context(closing(sqlite3.connect(path)))
    with c:
        c.execute(
            "CREATE TABLE events(id INTEGER PRIMARY KEY, ts DEFAULT CURRENT_TIMESTAMP,kind,agent,target,reply,body)"
        )
        c.execute(
            "INSERT INTO events(id,kind,agent,target,body) VALUES(0,'message','B','all','legacy')"
        )
    a = init("--channel", "wrong-default")
    b = init()
    assert not call(a, "read", agent="A")
    send(b, "tools/call", dict(name="read", arguments=dict(agent="A", wait=1)), 3)
    assert not select.select([b.stdout], [], [], 0.2)[0], "wait alias returned early"
    assert receive(b)["result"]["structuredContent"]["result"] == []
    assert call(b, "read", agent="A", after=-1)[0]["body"] == "legacy"
    w = start("--watch", "A", "--mentions-only")
    call(b, "post", agent="B", target="C", body="other")
    call(b, "post", agent="A", body="mine")
    mid = call(b, "post", agent="B", body="group")
    assert receive(a)["method"] == "notifications/claude/channel"
    assert [x["id"] for x in call(a, "read", agent="A")] == [mid]
    call(b, "post", agent="B", body="direct", reply=2)
    assert receive(w)[0]["body"] == "direct"
    assert receive(a)["method"] == "notifications/claude/channel"
    assert len(call(b, "read", agent="A", after=mid)) == 1
    # Label changes must redirect pushes without waking the former label.
    call(a, "read", agent="worker")
    call(b, "post", agent="B", target="A", body="other")
    direct = call(b, "post", agent="B", target="@worker", body="direct")
    assert f"#{direct}." in receive(a)["params"]["content"]
    assert call(a, "read", agent="worker", after=direct - 1)[0]["id"] == direct
    for alias in ("all", "ALL", "@all", "*"):
        mid = call(b, "post", agent="B", target=alias, body="sync", reply=direct)
        assert f"#{mid}." in receive(a)["params"]["content"]
        assert call(a, "read", agent="worker", after=mid - 1)[0]["id"] == mid
        for name in ("worker", "C"):
            rows = call(b, "read", agent=name, after=mid - 1)
            assert (
                len(rows) == 1
                and rows[0]["target"] == ""
                and rows[0]["reply"] == direct
            )
            assert not call(b, "read", agent=name, after=mid - 1, mentions_only=True)
        assert not call(b, "read", agent="B", after=mid - 1)
    with c:
        legacy = c.execute(
            "INSERT INTO events(kind,agent,target,body) VALUES('message','B','all','old writer')"
        ).lastrowid
    assert f"#{legacy}." in receive(a)["params"]["content"]
    assert call(a, "read", agent="worker", after=legacy - 1)[0]["id"] == legacy
    assert c.execute("SELECT target FROM events WHERE id=?", (legacy,)).fetchone() == (
        "",
    )
    assert c.execute("SELECT target FROM events WHERE id=0").fetchone() == ("all",)
    job = result(
        b,
        "task_create",
        agent="B",
        goal="Compare",
        check_result="Score",
        budget_minutes=120,
    )["task"]
    assert receive(a)["method"] == "notifications/claude/channel"
    # Several unacknowledged broadcasts result in one channel alert.
    call(b, "post", agent="B", body="batch1")
    call(b, "post", agent="B", body="batch2")
    assert not select.select([a.stdout], [], [], 0.8)[0], "broadcast alerts piled up"
    assert call(a, "read", agent="worker", after=legacy)[-1]["body"] == "batch2"
    rev = result(b, "board_sync", agent="B")
    assert result(b, "board_sync", agent="B", since=rev["revision"])["changed"] == []
    assert result(b, "gpu_status")["devices"]["gpu-a"]["fresh"] is False
    result(b,"resource_register",agent="B",task=job,device="lab/accel0",kind="npu")
    assert result(a,"resource_status",task=job)["resources"]["lab/accel0"]["capacity"] == 1
    item = call(b, "task_list")[0]
    assert item["id"] == job and 7100 < item["remaining_seconds"] <= 7200
    assert (
        result(b, "task_deadline", agent="B", task=job, deadline=item["deadline"])[
            "deadline"
        ]
        == item["deadline"]
    )
    work = result(b, "task_claim", agent="B", task=job, approach="test")["work"]
    assert call(b, "presence")[0]["work"] == work
    assert result(b, "review", agent="B", summary="Ready")["next_review"]
    assert not result(
        b, "task_update", agent="B", work=work, action="done", note="Evidence"
    )["closed"]
    assert not result(b, "task_close", agent="B", task=job, conclusion="Done")["closed"]
    call(b, "read", agent="B", watch_task=job, wait=0)
    assert result(
        b,
        "task_close",
        agent="B",
        task=job,
        conclusion="Done",
        outcome="met",
        evidence="Compared matched inputs",
    )["closed"]
    assert call(b, "task_list") == []
    send(
        b, "tools/call", dict(name="read", arguments=dict(agent="B", watch_task=job)), 3
    )
    assert receive(b)["result"]["isError"]
    parent = result(b, "task_create", agent="B", goal="Parent", check_result="Score", original_request="Test  both.\nReport costs.")[
        "task"
    ]
    call(b, "read", agent="B", watch_task=parent, wait=0)
    result(b, "task_deadline", agent="B", task=parent, deadline=item["deadline"])
    assert result(b, "task_deadline", agent="B", task=parent, deadline=None)["remaining_seconds"] is None
    child = result(
        b, "task_create", agent="B", goal="Child", check_result="Score", parent=parent
    )["task"]
    result(b, "task_request", agent="B", task=parent, text="Also time them.")
    quotes = call(b, "task_list", task=child)[0]["user_requests"]
    assert [q["text"] for q in quotes] == ["Test  both.\nReport costs.", "Also time them."]
    work = result(b, "task_claim", agent="C", task=child, approach="test")["work"]
    notice = result(
        b, "task_deadline", agent="B", task=parent, deadline=item["deadline"]
    )
    assert notice["notified"] == ["C"]
    assert (
        f"T{child} due"
        in call(b, "read", agent="C", after=legacy, mentions_only=True)[0]["body"]
    )
    result(b, "task_update", agent="C", work=work, action="done", note="Score 1")
    assert (
        result(
            b,
            "task_close",
            agent="C",
            task=child,
            conclusion="Score 1",
            outcome="met",
            evidence="1 meets target",
        )["parent"]
        == parent
    )
    detail = call(b, "task_list", task=parent)[0]
    assert detail["children"] == [child] and not detail["open_children"]
    assert (
        detail["child_results"][0]["conclusion"]
        == "[met] Score 1 Evidence: 1 meets target"
    )
    group = result(
        b, "task_create", agent="B", goal="Denoise", check_result="Score", parallel=True
    )["task"]
    result(b, "task_claim", agent="C", task=group, approach="history")
    closed = result(
        b,
        "task_close",
        agent="B",
        task=parent,
        conclusion="Paper done",
        outcome="met",
        evidence="verified",
    )
    assert closed["team_work"]["joinable"][0]["task"] == group
    print("PASS queue, deadline notices, child results and cross-task handoff over MCP")
    print(
        "PASS two clients, group, reply, filters, watcher, channel notifications and replay"
    )

    # Task text is not subject to arbitrary character caps. Use long Unicode
    # values and assert exact round trips through MCP and SQLite, not just
    # successful creation.
    a.kill()
    a.wait()

    def long_text(field):
        return field + " " + ("Žluťoučký kůň research " * 800).strip() + " END " + field

    goal = long_text("goal")
    check = long_text("check")
    approach = long_text("approach")
    resource = long_text("resource")
    note = long_text("note")
    summary = long_text("review")
    conclusion = long_text("conclusion")
    evidence = long_text("evidence")
    alternatives = long_text("alternatives")
    task = result(
        b, "task_create", agent="D", goal=goal, check_result=check, budget_minutes=120
    )["task"]
    detail = call(b, "task_list", task=task)[0]
    assert (detail["goal"], detail["check_result"]) == (goal, check)
    work = result(
        b, "task_claim", agent="D", task=task, approach=approach, resource=resource
    )["work"]
    result(
        b,
        "task_update",
        agent="D",
        work=work,
        action="progress",
        note=note,
        resource=resource + " updated",
    )
    result(b, "review", agent="D", summary=summary)
    attempt = call(b, "task_list", task=task)[0]["work"][0]
    assert (attempt["approach"], attempt["note"], attempt["resource"]) == (
        approach,
        note,
        resource + " updated",
    )
    result(b, "task_update", agent="D", work=work, action="done", note=note)
    assert result(
        b,
        "task_close",
        agent="D",
        task=task,
        conclusion=conclusion,
        outcome="blocked",
        evidence=evidence,
        alternatives=alternatives,
    )["closed"]
    expected = (
        f"[blocked] {conclusion} Evidence: {evidence} Alternatives: {alternatives}"
    )
    assert call(b, "task_list", task=task)[0]["conclusion"] == expected
    bodies = [x["body"] for x in call(b, "read", agent="E", after=legacy)]
    assert "Review: " + summary in bodies
    assert f"T{task} closed: {expected}" in bodies
    send(
        b,
        "tools/call",
        dict(
            name="task_create",
            arguments=dict(agent="D", goal="   ", check_result=check),
        ),
        3,
    )
    assert receive(b)["result"]["isError"]
    print(
        f"PASS unrestricted task text over MCP: {len(goal)} chars, {len(expected)}-char close"
    )

    def rejected(p, name, expected, **kwargs):
        send(p, "tools/call", dict(name=name, arguments=kwargs), 5)
        out = receive(p)["result"]
        assert out["isError"] and expected in str(out), out

    # Reproduce a generic read followed by a project role and a different inbox.
    listener = init("--channel", "generic")
    call(listener, "read", agent="Claude", after=999999)
    owner = "agent-red"
    first = call(b, "post", agent="Peer", target=owner, body="validate scores")
    seat = result(listener, "role", agent=owner, role="red-seat")
    assert seat["watch_after"] == first
    assert seat["unread_direct"]["count"] == 1
    assert seat["unread_direct"]["read"]["after"] == first - 1
    rejected(listener, "role", owner, agent="Claude", role="claude-main")
    rejected(listener, "read", owner, agent="Claude")
    rejected(listener, "post", owner, agent="Claude", body="wrong sender")
    rejected(listener, "task_claim", owner, agent="Claude", task=job, approach="wrong")
    rejected(
        listener,
        "gpu_reserve",
        owner,
        agent="Claude",
        work=1,
        device="gpu-a",
        workload="w",
        minutes=3,
    )
    rejected(b, "role", "red-seat", agent=owner, role="different")
    rejected(
        b, "post", owner, agent="Peer", target="agent-rde", body="bad target"
    )
    assert not c.execute(
        "SELECT id FROM events WHERE body IN ('wrong sender','bad target')"
    ).fetchall()
    assert not c.execute("SELECT 1 FROM identities WHERE role='claude-main'").fetchone()
    rev = result(listener, "board_sync", agent=owner)
    call(b, "post", agent="Peer", target="Claude", body="unrelated")
    last = call(b, "post", agent="Peer", target="@AGENT-RED", body="training")
    notice = receive(listener)["params"]["content"]
    assert owner in notice and f"#{last}." in notice, notice
    call(b, "read", after=first - 1)  # anonymous inspection never clears receipts
    delta = result(listener, "board_sync", agent=owner, since=rev["revision"])
    assert delta["changed"] == [] and delta["unread_direct"]["count"] == 2
    assert [
        r["id"] for r in call(listener, "read", agent=owner.upper(), after=last - 1)
    ] == [last]
    resumed = init()
    again = result(resumed, "role", agent="replacement", role="RED-SEAT")
    assert again["agent"] == owner and again["unread_direct"]["count"] == 1
    assert [x["id"] for x in call(resumed, "read", **again["unread_direct"]["read"])] == [first]
    assert result(resumed, "board_sync", agent=owner)["unread_direct"]["count"] == 0
    assert result(b, "board_sync", agent="Claude")["unread_direct"]["count"] == 1
    with c:
        c.executemany(
            "INSERT INTO events(kind,agent,target,body) VALUES('message','peer',?,?)",
            [(owner, str(i)) for i in range(52)],
        )
    assert len(call(resumed, "read", agent=owner, after=last, mentions_only=True)) == 50
    assert result(resumed, "board_sync", agent=owner)["unread_direct"]["count"] == 2
    assert len(call(resumed, "read", agent="", after=last)) == 50
    assert len(call(resumed, "read", pending_only=True)) == 2
    assert result(resumed, "board_sync", agent=owner)["unread_direct"]["count"] == 0
    print(
        "PASS one role, correct subscription, typo detection, reconnect and exact direct inbox pages"
    )

    # An already running client can offer through the local helper, then accept
    # through MCP (and vice versa) without restarting an active experiment.
    def local_gpu(*args):
        return json.loads(
            subprocess.check_output(
                [sys.executable, "lab-gpu", *map(str, args)],
                env=dict(os.environ, HOME=home, LAB_BOARD_DEVICES="devices.example.json"),
            )
        )

    trial = result(
        b,
        "task_create",
        agent="Peer",
        goal="handoff",
        check_result="complete",
        parallel=True,
        budget_minutes=25,
    )["task"]
    giver = result(b, "task_claim", agent="Peer", task=trial, approach="first")["work"]
    taker = result(resumed, "task_claim", agent=owner, task=trial, approach="second")[
        "work"
    ]
    old = result(
        b,
        "gpu_reserve",
        agent="Peer",
        device="gpu-a",
        work=giver,
        workload="first",
        minutes=5,
    )["booking"]
    assert local_gpu("offer", "Peer", old, taker, "valid", "--runtime-s", 3)["offered"]
    assert (
        result(resumed, "board_sync", agent=owner)["gpu_handoffs"][0]["booking"] == old
    )
    taken = result(
        resumed,
        "gpu_handoff",
        agent=owner,
        booking=old,
        action="accept",
        workload="second",
        minutes=3,
    )
    assert taken["granted"] and taken["work"] == taker
    assert result(
        resumed,
        "gpu_finish",
        agent=owner,
        booking=taken["booking"],
        outcome="valid",
        offer_to_work=giver,
    )["offered"]
    assert local_gpu("accept", "Peer", taken["booking"], "next", 4)["granted"]
    print("PASS old-client CLI and MCP handoff in both directions")
