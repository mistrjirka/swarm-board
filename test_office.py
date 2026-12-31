"""Run directly with Playwright installed. Uses a throwaway board and no model calls."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
from contextlib import ExitStack


def main():
    from playwright.sync_api import sync_playwright

    with ExitStack() as stack:
        home = stack.enter_context(tempfile.TemporaryDirectory())
        # Keep the browser cache in the real home while isolating the board server.
        import chat
        import swarm

        chat.state = Path(home) / ".local/state/lab-board"
        chat.setup()
        t = swarm.task_create("Oak", "Check offline search", "Verify rankings")["task"]
        w = swarm.task_claim("Oak", t, "test")["work"]
        other = swarm.task_create("Ash", "Run smoke tests", "Pass")["task"]
        swarm.task_claim("Ash", other, "test")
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
            viewport={"width": 1440, "height": 920}, reduced_motion="no-preference"
        )
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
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
        chat.post("Ash", "private message sample", "Oak")
        chat.post("Oak", "reply", "Ash")
        page.wait_for_function(
            """()=>document.querySelectorAll('[data-activity="talking"]').length===2"""
        )
        assert "private message sample" not in page.content()
        swarm.task_update("Oak", w, "blocked", "waiting")
        page.wait_for_selector(f'#stage[data-moving="{t}"]', timeout=8000)
        page.wait_for_selector("#stage[data-moving]", state="detached", timeout=12000)
        page.locator("#pause").click()
        page.set_viewport_size({"width": 390, "height": 864})
        page.wait_for_timeout(500)
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        assert not errors, errors
        print(
            "PASS clock, conversation, card transfer, mobile layout and palm clearance",
            clearance,
        )


if __name__ == "__main__":
    main()
