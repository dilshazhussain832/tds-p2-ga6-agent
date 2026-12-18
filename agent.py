import asyncio
import base64
import json
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from telethon import TelegramClient
from telethon.sessions import StringSession

STATE_FILE = Path("state.json")
BOT_USERNAME = "tdsiitmbot"
EXAM_BASE = "https://exam.sanand.workers.dev"


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"solved_tg_ids": [], "solved_slugs": [], "solved_charts": []}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def call_chat_completions(messages: list[dict], tools: list[dict]) -> dict:
    endpoints = []
    if os.environ.get("GEMINI_API_KEY"):
        endpoints.append((
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            os.environ["GEMINI_API_KEY"],
            "gemini-3.5-flash-lite",
        ))
    if os.environ.get("GROQ_API_KEY"):
        endpoints.append((
            "https://api.groq.com/openai/v1/chat/completions",
            os.environ["GROQ_API_KEY"],
            "llama-3.3-70b-versatile",
        ))
    if os.environ.get("GITHUB_TOKEN"):
        endpoints.append((
            "https://models.github.ai/inference/chat/completions",
            os.environ["GITHUB_TOKEN"],
            os.environ.get("LLM_MODEL", "openai/gpt-4o-mini"),
        ))
    if not endpoints:
        raise RuntimeError("No GEMINI_API_KEY, GROQ_API_KEY, or GITHUB_TOKEN found.")

    errs = []
    for url, key, model in endpoints:
        payload = json.dumps({
            "model": model,
            "messages": messages,
            "tools": tools,
            "temperature": 0,
        }).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Authorization": f"Bearer {key}",
                "User-Agent": "tds-agent/1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                raw_body = r.read().decode("utf-8", "ignore")
                if not raw_body.strip():
                    errs.append(f"{url} empty body (status {r.status})")
                    continue
                data = json.loads(raw_body)
                if isinstance(data, dict) and "choices" in data:
                    return data
                errs.append(f"{url} unexpected: {raw_body[:200]}")
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", "ignore")[:200]
            errs.append(f"{url} HTTP {e.code}: {err_body}")
        except Exception as e:
            errs.append(f"{url} error: {e}")
    raise RuntimeError(" ; ".join(errs))


def solve_with_llm(prompt: str, image_path: str | None = None) -> str:
    # Fast deterministic path for git blob hash tasks
    if "git hash-object" in prompt or "Git blob hash" in prompt:
        m = re.search(
            r"(?:without a newline|no trailing newline)\)?:\s*\n+\s*(.+?)\s*\n+\s*(?:Commit it|Run git hash-object)",
            prompt,
            re.S,
        )
        if m:
            line = m.group(1).strip()
            res = subprocess.run(
                ["git", "hash-object", "--stdin"],
                input=line.encode("utf-8"),
                capture_output=True,
                check=True,
            )
            return res.stdout.decode("utf-8").strip()

    user_content: list[dict] | str
    if image_path and Path(image_path).exists():
        b64 = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
        user_content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
        ]
    else:
        user_content = prompt

    messages = [
        {
            "role": "system",
            "content": (
                "You are an autonomous TDS exam & project solver. "
                "Use run_python or run_bash to compute exact answers deterministically. "
                "Do not guess when you can compute. "
                "When you have the final answer, output ONLY the exact final answer text with no markdown fences or extra commentary."
            ),
        },
        {"role": "user", "content": user_content},
    ]

    with tempfile.TemporaryDirectory() as workdir:
        for _ in range(8):
            resp = call_chat_completions(messages, TOOLS)
            msg = resp["choices"][0]["message"]
            messages.append(msg)
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                return (msg.get("content") or "").strip()
            for tc in tool_calls:
                fn = tc["function"]
                args = json.loads(fn.get("arguments") or "{}")
                result = exec_tool(fn["name"], args, workdir)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": result,
                    }
                )
    return ""


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "run_python",
            "description": "Execute Python 3 code in a temporary working directory and return stdout/stderr.",
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "Python code to execute."}
                },
                "required": ["code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_bash",
            "description": "Execute a bash command in a temporary working directory and return stdout/stderr.",
            "parameters": {
                "type": "object",
                "properties": {
                    "cmd": {"type": "string", "description": "Shell command to run."}
                },
                "required": ["cmd"],
            },
        },
    },
]


def exec_tool(name: str, args: dict, workdir: str) -> str:
    try:
        if name == "run_python":
            res = subprocess.run(
                ["python3", "-c", args["code"]],
                cwd=workdir,
                capture_output=True,
                text=True,
                timeout=60,
            )
        elif name == "run_bash":
            res = subprocess.run(
                ["bash", "-lc", args["cmd"]],
                cwd=workdir,
                capture_output=True,
                text=True,
                timeout=60,
            )
        else:
            return f"Unknown tool: {name}"
        out = (res.stdout or "") + (f"\nSTDERR:\n{res.stderr}" if res.stderr else "")
        return f"EXIT={res.returncode}\n{out[:8000]}"
    except Exception as e:
        return f"ERROR: {e}"


async def handle_telegram(state: dict) -> None:
    api_id = os.environ.get("TG_API_ID")
    api_hash = os.environ.get("TG_API_HASH")
    session = os.environ.get("TG_SESSION")
    if not (api_id and api_hash and session):
        print("[TG] Missing TG_API_ID / TG_API_HASH / TG_SESSION, skipping Telegram.")
        return

    client = TelegramClient(StringSession(session), int(api_id), api_hash)
    await client.start()
    try:
        bot = await client.get_entity(BOT_USERNAME)
        msgs = await client.get_messages(bot, limit=15)
        # Process oldest -> newest
        now_utc = datetime.now(timezone.utc)
        for m in reversed(msgs):
            if m.out or not m.text:
                continue
            if m.id in state["solved_tg_ids"]:
                continue
            if m.date and (now_utc - m.date).total_seconds() > 43200:
                state["solved_tg_ids"].append(m.id)
                continue

            # Ignore summary/results/welcome messages
            if "— results" in m.text or "No answer was received" in m.text:
                state["solved_tg_ids"].append(m.id)
                continue

            # Look for `/answer <slug> ...` or `/test_agent HASH`
            match = re.search(r"/answer\s+([a-zA-Z0-9_-]+)", m.text)
            is_test_agent = "Send /test_agent" in m.text
            if not match and not is_test_agent:
                continue
            slug = match.group(1) if match else "test_agent"
            # Skip known permanent/closed questions unless it's a new slug
            if slug in ("attendance",) or (slug != "test_agent" and slug in state["solved_slugs"]):
                state["solved_tg_ids"].append(m.id)
                continue

            print(f"[TG] Found new task msg={m.id} slug={slug}")
            feedback = ""
            solved = False
            for attempt in range(3):
                cmd_prefix = "/test_agent" if is_test_agent else f"/answer {slug}"
                prompt = (
                    f"Solve this Telegram bot task and return ONLY the exact ANSWER string to pass to `{cmd_prefix} ANSWER`.\n\n"
                    f"Task message:\n{m.text}\n"
                )
                if feedback:
                    prompt += f"\nPrevious attempt failed with bot reply:\n{feedback}\nFix the answer and try again."

                ans = solve_with_llm(prompt)
                if not ans:
                    continue
                cmd = ans if ans.startswith(cmd_prefix) else f"{cmd_prefix} {ans}"
                print(f"[TG] Attempt {attempt+1} sending: {cmd[:120]}")
                await client.send_message(bot, cmd, reply_to=m.id)
                await asyncio.sleep(5)
                latest = await client.get_messages(bot, limit=3)
                replies = [x.text for x in latest if not x.out and x.id > m.id and x.text]
                reply_text = "\n".join(replies)
                print(f"[TG] Bot reply: {reply_text[:200]}")
                if any(
                    ok in reply_text.lower()
                    for ok in ("correct", "recorded", "accepted", "earned", "right", "well done")
                ):
                    solved = True
                    break
                feedback = reply_text

            if solved:
                state["solved_tg_ids"].append(m.id)
                state["solved_slugs"].append(slug)
    finally:
        await client.disconnect()


def http_json(url: str, data: dict | None = None) -> dict:
    body = json.dumps(data).encode("utf-8") if data is not None else None
    headers = {"User-Agent": "Mozilla/5.0"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", "ignore")[:400]
        raise RuntimeError(f"HTTP {e.code} from {url}: {err_body}")


async def handle_ga6_chart(state: dict) -> None:
    email = os.environ.get("GA6_EMAIL")
    quiz_sign = os.environ.get("GA6_QUIZ_SIGN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not (email and quiz_sign and repo):
        print("[GA6] Missing GA6_EMAIL / GA6_QUIZ_SIGN / GITHUB_REPOSITORY, skipping GA6.")
        return

    qs = urllib.parse.urlencode(
        {"email": email, "quizSign": quiz_sign, "questionId": "q-night-chart-server"}
    )
    status = http_json(f"{EXAM_BASE}/night-chart-status?{qs}")
    print(f"[GA6] Status: active={status.get('active')} score={status.get('score')}")
    if not status.get("active"):
        return

    deadline_key = str(status.get("deadline", "active"))
    if deadline_key in state["solved_charts"] and float(status.get("score") or 0) >= 1.0:
        return

    chart_url = f"{EXAM_BASE}/questionData?{qs}"
    from playwright.async_api import async_playwright

    with tempfile.TemporaryDirectory() as tmp:
        shot_path = str(Path(tmp) / "chart.png")
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            await page.goto(chart_url, wait_until="networkidle", timeout=30000)
            await page.wait_for_timeout(2000)
            await page.screenshot(path=shot_path, full_page=True)
            dom_text = await page.evaluate("() => document.body.innerText")
            html_snip = await page.evaluate("() => document.documentElement.outerHTML.slice(0, 25000)")
            # Try probing SVG / Canvas / ECharts / Chart.js / Plotly / Highcharts / D3 data in page
            chart_data = await page.evaluate("""() => {
              const out = {};
              if (window.Chart && Chart.instances) {
                out.chartjs = Object.values(Chart.instances).map(c => c.data);
              }
              if (window.echarts) {
                out.echarts = Array.from(document.querySelectorAll('[_echarts_instance_]')).map(el => echarts.getInstanceByDom(el)?.getOption());
              }
              if (window.Highcharts && Highcharts.charts) {
                out.highcharts = Highcharts.charts.filter(Boolean).map(c => c.series.map(s => ({ name: s.name, data: s.options.data })));
              }
              const plotlyDiv = document.querySelector('.js-plotly-plot');
              if (plotlyDiv && plotlyDiv.data) {
                out.plotly = plotlyDiv.data;
              }
              const d3Data = Array.from(document.querySelectorAll('svg *')).map(el => el.__data__).filter(v => v !== undefined);
              if (d3Data.length) {
                out.d3 = d3Data.slice(0, 200);
              }
              out.scripts = Array.from(document.querySelectorAll('script')).map(s => s.textContent).filter(t => t && t.trim()).map(t => t.slice(0, 8000));
              out.svgs = Array.from(document.querySelectorAll('svg')).map(s => s.outerHTML.slice(0, 15000));
              return out;
            }""")
            await browser.close()

        prompt = (
            "You are solving GA6 'The chart without a CSV'.\n"
            "Extract the EXACT `assignment` ID and `values` (date codes mapped to whole-dollar integers) from the chart screenshot, DOM text, and HTML/SVG/chart data.\n"
            "Return ONLY a valid JSON object with keys `assignment`, `values`, and `extract_notes`.\n"
            f"DOM text:\n{dom_text[:4000]}\n\n"
            f"Chart JS/SVG data:\n{json.dumps(chart_data)[:15000]}\n\n"
            f"HTML snippet:\n{html_snip[:8000]}"
        )
        raw = solve_with_llm(prompt, image_path=shot_path)
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            print("[GA6] Failed to parse LLM JSON:", raw[:300])
            return
        parsed = json.loads(m.group(0))
        report = {
            "assignment": parsed["assignment"],
            "values": {k: int(round(float(v))) for k, v in parsed["values"].items()},
        }
        safe_dir = re.sub(r"[^a-zA-Z0-9_-]+", "-", deadline_key)[:40]
        out_dir = Path("charts") / safe_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        (out_dir / "README.md").write_text(
            f"# GA6 Chart Report\n\nAssignment: `{report['assignment']}`\n\nExtracted values in `report.json`.\n",
            encoding="utf-8",
        )
        (out_dir / "extract.txt").write_text(
            parsed.get("extract_notes", "Extracted via Playwright DOM/SVG & visual inspection."),
            encoding="utf-8",
        )

    # Commit & push so we get an immutable commit permalink
    subprocess.run(["git", "config", "user.name", "github-actions[bot]"], check=True)
    subprocess.run(["git", "config", "user.email", "github-actions[bot]@users.noreply.github.com"], check=True)
    subprocess.run(["git", "add", "charts"], check=True)
    subprocess.run(["git", "commit", "-m", f"Add GA6 chart report {safe_dir}"], check=True)
    subprocess.run(["git", "push"], check=True)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    permalink = f"https://github.com/{repo}/blob/{sha}/charts/{safe_dir}/report.json"
    print(f"[GA6] Waiting 4s for GitHub propagation, then submitting: {permalink}")
    await asyncio.sleep(4)
    res = {}
    for attempt in range(3):
        try:
            res = http_json(
                f"{EXAM_BASE}/night-chart-submit",
                {"email": email, "quizSign": quiz_sign, "url": permalink},
            )
            break
        except Exception as e:
            print(f"[GA6] Submit attempt {attempt+1} error: {e}")
            if attempt == 2:
                raise
            await asyncio.sleep(4)
    print(f"[GA6] Submit result: {res}")
    if float(res.get("score") or 0) > 0:
        state["solved_charts"].append(deadline_key)


async def main() -> None:
    state = load_state()
    errors = []
    try:
        await handle_telegram(state)
    except Exception as e:
        print(f"[TG] Error: {e}")
        errors.append(f"TG: {e}")
    try:
        await handle_ga6_chart(state)
    except Exception as e:
        print(f"[GA6] Error: {e}")
        errors.append(f"GA6: {e}")
    save_state(state)
    if errors:
        raise RuntimeError(" | ".join(errors))


if __name__ == "__main__":
    asyncio.run(main())
