"""Run directly with Playwright installed. Uses a throwaway board and no model calls."""

import json
import os
import struct
from pathlib import Path
import subprocess
import sys
import tempfile
from contextlib import ExitStack


def triangle():
    vertices = struct.pack("<9f", -1, 0, 0, 1, 0, 0, 0, 2, 0)
    meta = json.dumps({
        "asset": {"version": "2.0"},
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "buffers": [{"byteLength": len(vertices)}],
        "bufferViews": [{"buffer": 0, "byteLength": len(vertices)}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3,
                       "type": "VEC3", "min": [-1, 0, 0], "max": [1, 2, 0]}],
    }).encode()
    meta += b" " * (-len(meta) % 4)
    header = struct.pack("<4sIIII", b"glTF", 2, 28 + len(meta) + len(vertices), len(meta), 0x4E4F534A)
    return header + meta + struct.pack("<II", len(vertices), 0x004E4942) + vertices


def check_skins(page):
    oak = page.locator("button.desk-label", has_text="Oak")
    box = oak.bounding_box()
    page.mouse.click(box["x"] + box["width"]/2, box["y"] + 43, button="right")
    page.wait_for_selector("#skin[open]", timeout=3000)
    assert page.inner_text("#skin-agent") == "Oak"
    model = {"name": "sample.glb", "mimeType": "model/gltf-binary", "buffer": triangle()}
    page.set_input_files("#skin-file", model)
    page.click("#skin-save")
    page.wait_for_selector('[data-skin="body"]', timeout=5000)
    assert oak.get_attribute("data-skin") == "body"
    assert page.locator("[data-skin]").count() == 1
    oak.click(button="right")
    page.set_input_files("#skin-file", dict(model, buffer=b"bad"))
    page.click("#skin-save")
    page.wait_for_selector("#skin-status:has-text('binary')", timeout=3000)
    assert oak.get_attribute("data-skin") == "body"
    page.select_option("#skin-part", "head")
    page.set_input_files("#skin-file", model)
    page.click("#skin-save")
    page.wait_for_selector('[data-skin="head"]', timeout=5000)
    page.reload()
    page.wait_for_selector('[data-skin="head"]', timeout=10000)
    assert oak.get_attribute("data-skin") == "head"


def main():
    from playwright.sync_api import sync_playwright

    with ExitStack() as stack:
        home = stack.enter_context(tempfile.TemporaryDirectory())
        # Keep the browser cache in the real home while isolating the board server.
        import dashboard_auth
        dashboard_auth.PASSWORD = Path(home) / ".local/state/lab-board/dashboard.scrypt"
        dashboard_auth.save("test-password-1234")
        import chat
        import swarm

        chat.state = Path(home) / ".local/state/lab-board"
        chat.setup()
        t = swarm.task_create("Oak", "Check offline search", "Verify rankings")["task"]
        w = swarm.task_claim("Oak", t, "test")["work"]
        swarm.task_update("Oak", w, "progress", "Editing", stage="editing")
        other = swarm.task_create("Ash", "Run smoke tests", "Pass")["task"]
        import hardware
        import resources
        import time

        v = swarm.task_claim("Ash", other, "test")["work"]
        resources.resource_register("Ash", other, "studio/npu", "npu")
        hardware.gpu_reserve("Ash", v, "studio/npu", "inference", 10)
        with swarm.transaction() as c:
            c.execute("INSERT INTO gpu_samples VALUES(?,?,?,?,?,?,?)",
                      ("studio/npu", int(time.time()), None, None, 99, 1, 0))
        server = subprocess.Popen(
            [sys.executable, "dashboard.py", "--port", "0"],
            env=dict(os.environ, HOME=home),
            stdout=subprocess.PIPE,
            text=True,
        )
        stack.callback(server.wait, timeout=5)
        stack.callback(server.terminate)
        url = server.stdout.readline().strip()
        pw = stack.enter_context(sync_playwright())
        browser = pw.chromium.launch(
            executable_path=os.getenv("BROWSER_BIN"),
            channel=os.getenv("BROWSER_CHANNEL"),
            args=["--enable-unsafe-swiftshader", "--use-angle=swiftshader"],
        )
        stack.callback(browser.close)
        page = browser.new_page(
            viewport={"width": 1440, "height": 920}, device_scale_factor=1,
            reduced_motion="no-preference",
        )
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        assert "Check offline search" not in page.content()
        assert page.request.get(url + "events").status == 401
        page.fill("input[name=password]", "test-password-1234")
        page.click("form button")
        page.wait_for_selector('[data-activity="typing"]', timeout=15000)
        first = page.locator("#clock").inner_text()
        page.wait_for_function(
            "old=>document.querySelector('#clock').textContent!==old", arg=first
        )
        clearance = page.evaluate("""async ()=>{
          const {stroke}=await import('/office.js');
          let min=Infinity;
          for(let n=0;n<720;n++)for(const side of [0,1]){
            const a=stroke(n*Math.PI/180,side);
            const palm=.64+.32+.021*Math.cos(a)-.449*Math.sin(a)-Math.hypot(.08*Math.cos(a),.103*Math.sin(a));
            min=Math.min(min,palm-(.919+.009/2));
          }
          return min;
        }""")
        assert 0 < clearance < 0.02, clearance
        peak, rim_y, rim_z, vacant, reused = page.evaluate("""async ()=>{
          const {sipPose,assignSeats}=await import('/office.js');
          let peak=-Infinity;
          for(let i=0;i<=100;i++){
            const p=sipPose(i/100);
            peak=Math.max(peak,p.y+.11*Math.cos(p.tilt)-.1*Math.sin(p.tilt));
          }
          const p=sipPose(1);
          const initial=assignSeats([], [{name:'Oak'},{name:'Ash'}]);
          const vacant=assignSeats(initial,[{name:'Ash',chatting:true}]);
          return [peak,p.y+.11*Math.cos(p.tilt)+.1*Math.sin(p.tilt),
                  p.z+.11*Math.sin(p.tilt)-.1*Math.cos(p.tilt),vacant,
                  assignSeats(vacant,[{name:'Ash'},{name:'Elm'}])];
        }""")
        assert peak < 1.03 - .036
        assert abs(rim_y - .91) < 1e-6 and abs(rim_z - .33) < 1e-6
        assert vacant == [None, "Ash"] and reused == ["Elm", "Ash"]
        stage = page.locator("#stage")
        desks = stage.get_attribute("data-desks")
        assert int(desks) >= 2
        assert stage.locator("[data-activity]").first.bounding_box()["height"] <= 23
        check_skins(page)
        chat.post("Ash", "private message sample", "Oak")
        chat.post("Oak", "reply", "Ash")
        page.wait_for_function(
            """()=>document.querySelectorAll('[data-conversation]').length===2"""
        )
        assert stage.get_attribute("data-desks") == desks
        assert page.locator('[data-skin="head"][data-conversation]').count() == 1
        assert "private message sample" in page.content()
        assert not stage.locator('[data-activity="coffee"]').count()
        assert stage.locator('.quote').count() == 2
        assert stage.locator('[data-activity="monitoring"][data-conversation]').count() == 1
        assert stage.locator('[data-activity="typing"]').count() == 1
        swarm.task_update("Oak", w, "blocked", "waiting")
        page.wait_for_selector(f'#stage[data-moving="{t}"]', timeout=8000)
        page.wait_for_selector("#stage[data-moving]", state="detached", timeout=12000)
        page.locator("#pause").click()
        page.set_viewport_size({"width": 390, "height": 864})
        # A software renderer may still be drawing the desktop frame after resize.
        page.wait_for_function("""() => {
            const stage = document.querySelector('#stage');
            const canvas = stage.querySelector('canvas');
            return stage.clientWidth <= innerWidth && canvas.width === stage.clientWidth;
        }""")
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        assert stage.locator('[data-activity="monitoring"]').evaluate("el=>el.scrollWidth<=el.clientWidth")
        scene = stage.bounding_box()
        clock = page.locator("#clock").bounding_box()
        assert clock["y"] + clock["height"] <= scene["y"]
        assert page.locator("#pause").bounding_box()["y"] >= scene["y"] + scene["height"]
        page.locator('[data-skin="head"]').click(button="right")
        page.click("#skin-reset")
        page.wait_for_selector("[data-skin]", state="detached", timeout=3000)
        page.locator("button.desk-label", has_text="Oak").click()
        assert "Check offline search" in page.inner_text("#detail")
        page.click('[data-tab="activity"]')
        page.locator("#timeline [data-type=message]", has_text="private message sample").first.click()
        assert "private message sample" in page.inner_text("#detail")
        with swarm.transaction() as c:
            c.execute("UPDATE work SET updated=updated-3700 WHERE agent='Ash'")
            c.execute("UPDATE agent_seen SET seen=seen-3700 WHERE agent='Ash'")
            c.execute("UPDATE events SET ts=datetime(ts,'-3700 seconds') WHERE agent='Ash'")
        page.wait_for_selector('#stage [data-activity][data-key="Ash"]', state="detached", timeout=12000)
        assert "Offline" in page.locator('#people [data-key="Ash"]').text_content()
        assert "99%" in page.locator('#equipment [data-key="studio/npu"]').text_content()
        dashboard_auth.save("replacement-test-password")
        page.wait_for_selector("input[name=password]", timeout=12000)
        assert "private message sample" not in page.content()
        assert page.request.get(url+"events").status == 401
        assert not errors, errors
        print(
            "PASS skins, seats, coffee, clock, conversation, card transfer, mobile layout and palm clearance",
            clearance,
        )


if __name__ == "__main__":
    main()
