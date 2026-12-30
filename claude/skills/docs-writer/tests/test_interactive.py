#!/usr/bin/env python3
"""Drive every docs-writer widget in headless Chromium and assert it reacts.

Renders a fixture that embeds every snippet (plus code, table, callout,
<details>), once in batch mode (2 pages + search.json) and once in single-page
mode, opens the output over file:// and uses each widget the way a reader
would: click, drag, type, keyboard. Any console error or uncaught page error
fails the check that caused it.

    python3 tests/test_interactive.py        # exit 0 = all pass, 1 = failures
Prints SKIP and exits 0 when playwright (or its Chromium) is not installed.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import traceback
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from threading import Lock

try:
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    from playwright.sync_api import sync_playwright
except ImportError:
    print(
        "SKIP  test_interactive: python playwright not installed "
        "(pip install playwright && playwright install chromium)"
    )
    sys.exit(0)

SKILL_DIR = Path(__file__).resolve().parent.parent
RENDER = SKILL_DIR / "render.py"
TIMEOUT_MS = 30_000
OUTPUT_LOCK = Lock()

INDEX_MD = """# Project docs

Start here: an index of every page with a cross-page search box.

<div data-snippet="search-widget"></div>

## Pages

See [widgets](widgets.html) for the interactive reference.
"""

TERM_STEPS = [
    {"type": "ps1", "text": "$ "},
    {"type": "cmd", "text": "deployctl push --env staging\n"},
    {"type": "out-info", "text": "Uploading 3 artefacts...\n"},
    {"type": "pause", "ms": 100},
    {"type": "out-success", "text": "Deployed build 42 to staging\n"},
    {"type": "ps1", "text": "$ "},
    {"type": "cmd", "text": "deployctl status\n"},
    {"type": "out-stdout", "text": "staging: healthy (build 42)\n"},
]
TERM_TRANSCRIPT = "".join(s.get("text", "") for s in TERM_STEPS)


# Kept out of the f-string below: Python < 3.12 forbids backslashes in
# f-string expressions.
LINTER = {
    "label": "Paste a release note title",
    "rules": [
        {
            "name": "Conventional type",
            "pattern": r"^(feat|fix|docs|chore)(\(.+\))?: ",
            "hint": "Start with feat:, fix:, ...",
        },
        {
            "name": "No trailing period",
            "pattern": r"\.$",
            "flags": "gm",
            "mode": "forbid",
            "level": "warn",
            "hint": "Drop the final period.",
        },
    ],
    "example": "fix: roll back build 42",
}


def j(obj) -> str:
    return json.dumps(obj, indent=1)


WIDGETS_MD = f"""# Deployment reference

Rollback, promote and inspect deployments with deployctl.

<div data-snippet="tutorial-cards">
<script type="application/json">
{
    j(
        [
            {
                "anchor": "rolling-back",
                "label": "HOW-TO 1",
                "title": "Roll back",
                "desc": "Return to the previous build.",
                "level": "easy",
                "badges": ["Easy", "~2 min"],
            },
            {
                "anchor": "command-reference",
                "label": "REFERENCE",
                "title": "Commands",
                "desc": "Every deployctl subcommand.",
                "badges": ["Lookup"],
            },
        ]
    )
}
</script>
</div>

## Choosing a target

<div data-snippet="comparison-tabs" data-home-label="default">
<script type="application/json">
{
    j(
        {
            "home": "vm",
            "items": {
                "vm": {
                    "name": "Virtual machine",
                    "icon": "V",
                    "rows": {"Cold start": "none", "Cost": "fixed"},
                },
                "k8s": {
                    "name": "Kubernetes",
                    "icon": "K",
                    "rows": {"Cold start": "seconds", "Cost": "per node"},
                },
                "fn": {
                    "name": "Functions",
                    "icon": "F",
                    "rows": {"Cold start": "100 ms+", "Cost": "per call"},
                },
            },
        }
    )
}
</script>
</div>

<div data-snippet="chooser-quiz">
<script type="application/json">
{
    j(
        {
            "title": "Which target fits?",
            "questions": [
                {
                    "key": "traffic",
                    "prompt": "Traffic pattern?",
                    "options": [
                        {"value": "steady", "label": "Steady"},
                        {"value": "spiky", "label": "Spiky", "hint": "bursts"},
                    ],
                },
                {
                    "key": "ops",
                    "prompt": "Ops team?",
                    "options": [
                        {"value": "yes", "label": "Yes"},
                        {"value": "no", "label": "No"},
                    ],
                },
            ],
            "recommend": [
                {
                    "match": {"traffic": "spiky", "ops": "no"},
                    "pick": "Functions",
                    "why": "Scales to zero.",
                    "runners": ["fn"],
                },
                {
                    "match": {"traffic": "steady", "ops": "yes"},
                    "pick": "Kubernetes",
                    "why": "Steady load, team to run it.",
                },
                {
                    "match": {},
                    "pick": "Virtual machine",
                    "why": "Simplest default.",
                    "link": "#choosing-a-target",
                },
            ],
        }
    )
}
</script>
</div>

## Architecture

<div data-snippet="architecture-diagram">
<script type="application/json">
{
    j(
        {
            "layers": [
                {
                    "name": "Clients",
                    "color": "#10b981",
                    "count": "2 apps",
                    "chips": [
                        {"label": "web", "tip": "Single-page app"},
                        {"label": "cli", "tip": "deployctl binary"},
                    ],
                },
                {
                    "name": "API",
                    "color": "#3b82f6",
                    "chips": [{"label": "gateway", "tip": "Auth and routing"}],
                },
                {
                    "name": "Data",
                    "color": "#f59e0b",
                    "chips": [{"label": "postgres", "tip": "Build metadata"}],
                },
            ]
        }
    )
}
</script>
</div>

## Rolling back

A rollback swaps the live build for the previous one.

<div data-snippet="before-after-slider">
<div data-bas-before><p>BEFORE-STATE build 42 live</p></div>
<div data-bas-after><p>AFTER-STATE build 41 live</p></div>
</div>

<div data-snippet="terminal-simulator" data-title="deploy session">
<script type="application/json">
{j(TERM_STEPS)}
</script>
</div>

```bash
deployctl rollback --to previous
```

> [TIP] Read the [status page](#command-reference) before rolling back.

<details>
<summary>Why not redeploy?</summary>
<p>HIDDEN-DETAIL a redeploy rebuilds from source.</p>
</details>

## Command reference

<div data-snippet="command-cheatsheet" data-label="deployctl commands">
<script type="application/json">
{
    j(
        [
            {
                "name": "push",
                "args": "--env ENV",
                "description": "Upload and deploy a build.",
            },
            {
                "name": "rollback",
                "args": "--to BUILD",
                "description": "Restore an earlier build.",
            },
            {"name": "status", "args": "", "description": "Show live build health."},
            {
                "name": "promote",
                "args": "FROM TO",
                "description": "Copy a build between environments.",
            },
        ]
    )
}
</script>
</div>

| Flag | Default |
|------|---------|
| --env | staging |
| --dry-run | false |
| --apply | true |

### Commit messages

<div data-snippet="live-linter">
<script type="application/json">
{j(LINTER)}
</script>
</div>

### Config playground

<div data-snippet="playground-2col">
<script type="application/json">
{
    j(
        {
            "title": "Config to plan",
            "left_label": "deploy.toml",
            "right_label": "Plan",
            "presets": [
                {
                    "label": "staging",
                    "left": "env = 'staging'",
                    "right": "1 node",
                    "note": "Staging uses <code>1</code> node.",
                },
                {
                    "label": "prod",
                    "left": "env = 'prod'",
                    "right": "3 nodes",
                    "note": "PROD-NOTE three nodes.",
                },
            ],
        }
    )
}
</script>
</div>

### Search

<div data-snippet="search-widget"></div>

## Appendix

Closing words.
"""


def render(proj: Path) -> None:
    """Batch-render the 2-page project, then single-render widgets.md over it
    (SKILL.md step 3, then step 2)."""
    src = proj / "docs-source"
    src.mkdir(parents=True)
    (src / "index.md").write_text(INDEX_MD)
    (src / "widgets.md").write_text(WIDGETS_MD)
    subprocess.run(
        [sys.executable, str(RENDER), "--root", str(proj)],
        check=True,
        capture_output=True,
    )
    index = json.loads((proj / "documentation" / "search.json").read_text())
    assert {r["slug"] for r in index} == {"index", "widgets"}, index
    subprocess.run(
        [
            sys.executable,
            str(RENDER),
            str(src / "widgets.md"),
            str(proj / "documentation" / "widgets.html"),
        ],
        check=True,
        capture_output=True,
    )


# ---------------------------------------------------------------- checks
# Each check gets a fresh page already at widgets.html (or index.html).


class ReactionClock:
    """Freeze widget timers before dispatch, independently of Playwright's timeout.

    A synchronous response must already be present at virtual time zero.
    Advance only the allowed widget time for debounced or animated responses.
    Leave the clock running at real speed during stability checks.
    """

    def __init__(self, page):
        self.page = page
        # Keep native time available to synchronous code (including a blocking
        # handler that spins on performance.now() or Date.now()).
        native = page.evaluate_handle(
            "() => ({now: performance.now.bind(performance), Date})"
        )
        page.clock.install(time=0)
        page.evaluate("window.widgetTime = Date.now.bind(Date); void 0")
        page.evaluate(
            "native => { performance.now = native.now; window.Date = native.Date; }",
            native,
        )

    def __enter__(self):
        # pause_at takes epoch seconds. Jump forward before the user action,
        # never between dispatch and the assertion.
        self.page.clock.pause_at(
            self.page.evaluate("(window.widgetTime || Date.now)()") / 1000 + 60
        )
        return self

    def __exit__(self, *exc):
        self.page.clock.resume()

    def transition(self, selector, prop, budget):
        # Check requested timing even if frames are dropped. CSS transitions
        # name the property directly, keyframes use its JavaScript spelling.
        self.expect(
            """({selector, prop, budget}) => {
                const key = prop.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
                return [...document.querySelectorAll(selector)].every(el =>
                    el.getAnimations().every(a => {
                        if (a.transitionProperty !== prop &&
                            !a.effect.getKeyframes().some(frame => key in frame))
                            return true;
                        const end = a.effect.getComputedTiming().endTime;
                        return end <= budget
                            && end <= budget * Math.abs(a.playbackRate);
                    }));
            }""",
            {"selector": selector, "prop": prop, "budget": budget},
        )

    def native(self, condition, arg=None, *, budget=5000, transition=None):
        """Return the unused portion of the release check's response budget."""
        if transition:
            self.transition(*transition, budget)
        if not budget:
            self.expect(condition, arg)
            return 0

        # Playwright polls on native frames even with widget timers paused.
        # Charge at most one normal frame per poll so missed frames on a busy
        # host don't spend the response budget. Keep the driver timeout as a
        # backstop if Chromium stops producing frames altogether.
        state = self.page.evaluate_handle("() => ({})")
        result = self.page.wait_for_function(
            """({state, arg, budget}) => {
                const now = performance.now();
                state.left ??= budget;
                state.left -= Math.min(now - (state.last ?? now), 1000 / 60);
                state.last = now;
                if (state.left < 0) return {remaining: -1};
                const value = (CONDITION);
                const ready = typeof value === 'function' ? value(arg) : value;
                return ready && {remaining: Math.floor(state.left)};
            }""".replace("CONDITION", condition),
            arg={"state": state, "arg": arg, "budget": budget},
        )
        remaining = result.json_value()["remaining"]
        assert remaining >= 0, f"no response within {budget} ms: {condition} {arg!r}"
        return remaining

    def expect(self, condition, arg=None, *, budget=0, step=None):
        remaining = budget
        while not self.page.evaluate(condition, arg):
            assert remaining, f"no response within {budget} ms: {condition} {arg!r}"
            tick = min(step or budget, remaining)
            self.page.clock.run_for(tick)
            remaining -= tick


def check_tabs(page, settle):
    tabs = page.locator(".pkit-cmp-tab")
    assert tabs.count() == 2
    right = page.locator(".pkit-cmp-col:not(.home) h4")
    assert "Kubernetes" in right.inner_text()
    tabs.nth(1).click()
    assert "Functions" in right.inner_text(), "click did not switch the panel"
    assert "per call" in page.locator(".pkit-cmp-col:not(.home)").inner_text()
    # Keyboard: focus the first tab and press Enter to switch; focus stays on a
    # tab so Tab and the arrow keys keep working.
    tabs.nth(0).focus()
    page.keyboard.press("Enter")
    assert "Kubernetes" in right.inner_text(), "Enter did not switch the panel"
    focused = page.evaluate("document.activeElement.className")
    assert "pkit-cmp-tab" in focused, (
        f"focus lost after activating a tab (now on {focused!r})"
    )
    selected = """() => document.activeElement.dataset.key === 'fn'
        && document.querySelector('.pkit-cmp-tab[aria-selected="true"]')
            .innerText.trim().endsWith('Functions')"""
    with ReactionClock(page) as clock:
        page.keyboard.press("ArrowRight")
        assert "Functions" in right.inner_text(), "ArrowRight did not move to next tab"
        clock.expect(selected)
    settle(selected)
    assert (
        page.locator('.pkit-cmp-tab[aria-selected="true"]')
        .inner_text()
        .strip()
        .endswith("Functions")
    )


def check_slider(page, settle):
    root = page.locator(".pkit-bas")
    root.scroll_into_view_if_needed()
    assert "AFTER-STATE" in root.locator(".pkit-bas__layer--after").inner_text()
    assert "BEFORE-STATE" in root.locator(".pkit-bas__layer--before").inner_text()

    def clip():
        return page.evaluate(
            "getComputedStyle(document.querySelector('.pkit-bas__layer--after'))"
            ".clipPath"
        )

    rng = root.locator(".pkit-bas__range")
    assert rng.input_value() == "50" and "50%" in clip()
    # Keyboard
    aligned = """v => document.querySelector('.pkit-bas__range').value === v
        && document.querySelector('.pkit-bas__handle').style.left === v + '%'"""
    with ReactionClock(page) as clock:
        rng.focus()
        for _ in range(5):
            page.keyboard.press("ArrowRight")
        assert rng.input_value() == "55", rng.input_value()
        clock.transition(".pkit-bas__layer--after", "clip-path", 5000)
        clock.expect(
            "getComputedStyle(document.querySelector('.pkit-bas__layer--after')).clipPath"
            ".includes('45%')",
            budget=5000,
            step=100,
        )
        # Drag the range thumb
        box = rng.bounding_box()
        y = box["y"] + box["height"] / 2
        page.mouse.move(box["x"] + box["width"] * 0.55, y)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * 0.85, y, steps=5)
        page.mouse.up()
        assert int(rng.input_value()) >= 80, f"thumb drag: value {rng.input_value()}"
        # Drag the handle on the picture itself
        vp = root.locator(".pkit-bas__viewport").bounding_box()
        hy = vp["y"] + vp["height"] / 2
        page.mouse.move(vp["x"] + vp["width"] * 0.85, hy)
        page.mouse.down()
        page.mouse.move(vp["x"] + vp["width"] * 0.2, hy, steps=5)
        page.mouse.up()
        v = int(rng.input_value())
        assert 15 <= v <= 25, (
            f"dragging the handle in the picture did not move the slider (value {v})"
        )
        clock.expect(aligned, str(v))
    settle(aligned, str(v))


def check_quiz(page, settle):
    q = page.locator(".pkit-chooser")
    assert q.locator(".pkit-cq-title").inner_text() == "Which target fits?"
    assert "1 of 2" in q.locator("[data-cq-progress]").inner_text()
    fallback = """() => document.querySelector('.pkit-cq-r-pick')
        ?.innerText.includes('Virtual machine')"""
    with ReactionClock(page) as clock:
        q.locator(".pkit-cq-option", has_text="Spiky").click()
        assert "2 of 2" in q.locator("[data-cq-progress]").inner_text()
        q.locator('[data-act="back"]').click()
        assert "1 of 2" in q.locator("[data-cq-progress]").inner_text()
        q.locator(".pkit-cq-option", has_text="Spiky").click()
        q.locator(".pkit-cq-option", has_text="No").click()
        assert "Functions" in q.locator(".pkit-cq-r-pick").inner_text()
        assert "traffic=spiky" in q.locator(".pkit-cq-trail").inner_text()
        q.locator('[data-act="restart"]').click()
        q.locator(".pkit-cq-option", has_text="Steady").click()
        q.locator(".pkit-cq-option", has_text="No").click()
        clock.expect(fallback)
    settle(fallback)


def wait_for_stable(page, errors, condition, arg=None, *, ms=220, watch=None):
    """Wait for readiness, then check again without retrying a regression.

    Playwright's timeout runs in real time even when playback uses a fake
    clock. Allow CSS transitions and delayed errors to reach the page.
    """
    page.wait_for_function(condition, arg=arg)
    changed = watch() if watch else None
    page.wait_for_timeout(ms)
    page.wait_for_function(
        "() => new Promise(done => requestAnimationFrame(() => "
        "requestAnimationFrame(() => done(true))))",
        timeout=10000,
    )
    assert page.evaluate(condition, arg), (
        f"state changed during {ms} ms: {arg!r} {condition}"
    )
    if changed:
        assert not changed.evaluate("check => check()"), "terminal restarted or changed"
    assert not errors, "browser reported errors"


def check_terminal(page, settle):
    t = page.locator(".pkit-term")
    screen = t.locator("[data-tm-screen]")

    def btn(a):
        return t.locator(f'[data-act="{a}"]')

    def watch_stopped():
        # Record even a brief restart or output erased between checks.
        return t.evaluate_handle(
            """term => {
                let changed = false;
                const observer = new MutationObserver(() => { changed = true; });
                observer.observe(term.querySelector('[data-tm-screen]'),
                    {subtree: true, childList: true, characterData: true});
                const controls = '[data-act="play"], [data-act="pause"]';
                for (const button of term.querySelectorAll(controls))
                    observer.observe(button, {attributeFilter: ['disabled']});
                return () => {
                    observer.disconnect();
                    return changed;
                };
            }"""
        )

    controls_stopped = """() =>
        document.querySelector('.pkit-term [data-act="pause"]').disabled
        && !document.querySelector('.pkit-term [data-act="play"]').disabled"""
    stopped = """({text, width}) => {
        const term = document.querySelector('.pkit-term');
        return !term.querySelector('[data-act="play"]').disabled
            && term.querySelector('[data-act="pause"]').disabled
            && term.querySelector('[data-tm-screen]').textContent === text
            && term.querySelector('[data-tm-progress]').style.width === width;
    }"""

    assert t.locator("[data-tm-title]").inner_text() == "deploy session"
    clock = ReactionClock(page)
    paused_at = TERM_TRANSCRIPT.splitlines(keepends=True)[0]
    uploaded = "() => !!document.querySelector('[data-tm-screen] .out-info')"
    with clock:
        t.scroll_into_view_if_needed()
        # Share the auto-play budget between intersection and playback.
        # Only then advance timers belonging to the auto-play response.
        visible = page.evaluate_handle("""() => {
            const state = {visible: false};
            const io = new IntersectionObserver(entries => {
                if (entries.some(e => e.isIntersecting)) {
                    io.disconnect();
                    state.visible = true;
                }
            }, {threshold: 0.4});
            io.observe(document.querySelector('.pkit-term'));
            return state;
        }""")
        remaining = clock.native("state => state.visible", visible, budget=3000)
        clock.expect(
            "document.querySelector('[data-tm-screen]').textContent.length > 3",
            budget=remaining,
            step=100,
        )
        btn("restart").click()
        assert screen.text_content() == ""
        # Step would invalidate a leaked playback token itself. Give the
        # interrupted command enough virtual time to reach the next output.
        page.clock.run_for(1500)
        assert screen.text_content() == "", "old playback survived Restart"
        assert btn("play").is_enabled() and btn("pause").is_disabled()
        btn("step").click()
        btn("step").click()
        clock.expect(
            "text => document.querySelector('[data-tm-screen]').textContent === text",
            paused_at,
            budget=5000,
            step=200,
        )
        btn("play").click()
        clock.expect(uploaded, budget=150)
    settle(uploaded)
    # Timers stay frozen from Play through Pause. Also bound renderer CPU
    # consumption so a blocking handler cannot masquerade as synchronous.
    metrics = page.context.new_cdp_session(page)
    metrics.send("Performance.enable", {"timeDomain": "threadTicks"})

    def cpu_ms():
        values = metrics.send("Performance.getMetrics")["metrics"]
        return next(v["value"] for v in values if v["name"] == "ScriptDuration") * 1000

    with clock:
        btn("restart").click()
        assert screen.text_content() == ""
        btn("speed").click()
        btn("speed").click()
        assert btn("speed").inner_text() == "4×"
        btn("play").click()
        # At 4x the prompt takes 15 ms and each character takes 10 ms.
        clock.expect(
            "!!document.querySelector('[data-tm-screen] .cmd')", budget=120, step=25
        )
        # ScriptDuration includes unrelated scripts around a Playwright
        # click. Only flag blocking work if the click handler itself also
        # took that long. Frozen timers independently reject deferred Pause.
        pause = btn("pause")
        duration = pause.evaluate_handle("""button => {
            let start, elapsed;
            button.addEventListener('click', () => { start = performance.now(); },
                {capture: true, once: true});
            button.addEventListener('click', () => {
                elapsed = performance.now() - start;
            }, {once: true});
            return () => elapsed;
        }""")
        pause.hover()
        page.mouse.down()
        start = cpu_ms()
        page.mouse.up()
        cpu = cpu_ms() - start
        clock.expect(controls_stopped)
        elapsed = duration.evaluate("read => read()")
        assert elapsed is not None, "Pause did not receive a click"
        assert elapsed < 40 or cpu < 15, (
            f"Pause blocked for {elapsed:.1f} ms ({cpu:.1f} ms of script CPU)"
        )
        page.clock.run_for(10)
        paused = {"text": paused_at, "width": "25%"}
        clock.expect(stopped, paused, budget=140, step=10)
    settle(stopped, paused, ms=1000, watch=watch_stopped)
    finished = {"text": TERM_TRANSCRIPT, "width": "100%"}
    with clock:
        # CSS can outrun frozen JavaScript between typing ticks. Hold the
        # final width transition until playback stops, then let it finish
        # on real frames with any end-of-playback listeners installed.
        finish_transition = t.locator("[data-tm-progress]").evaluate_handle(
            """bar => {
                let transition;
                const observer = new MutationObserver(() => {
                    if (bar.style.width !== '100%') return;
                    transition = bar.getAnimations().find(
                        a => a.transitionProperty === 'width');
                    transition?.pause();
                    observer.disconnect();
                });
                observer.observe(bar, {attributeFilter: ['style']});
                return () => transition?.play();
            }"""
        )
        btn("play").click()
        clock.expect(
            "document.querySelector('[data-tm-progress]').style.width === '100%'",
            budget=10000,
            step=10,
        )
        clock.expect(controls_stopped, budget=5000, step=10)
        # The controls' timeout must not extend the transcript deadline.
        clock.expect(stopped, finished)
        finish_transition.evaluate("play => play()")
    settle(stopped, finished, ms=350, watch=watch_stopped)


def check_cheatsheet(page, settle):
    c = page.locator(".pkit-cmd")
    assert c.locator("tbody tr").count() == 4
    assert c.locator("[data-cmd-count]").inner_text() == "4 / 4"
    count = "n => document.querySelector('[data-cmd-count]').textContent === n + ' / 4'"
    field = c.locator(".pkit-cmd-filter")
    with ReactionClock(page) as clock:
        field.fill("rollback")
        clock.expect(count, 1, budget=5000, step=120)
        assert c.locator("tbody tr:visible").count() == 1
        assert "rollback" in c.locator("tbody tr:visible").inner_text()
        field.fill("zzzz")
        clock.expect(
            "document.querySelector('[data-cmd-empty]').offsetHeight > 0",
            budget=5000,
            step=120,
        )
        assert c.locator("[data-cmd-empty]").is_visible()
        field.fill("")
        clock.expect(count, 4, budget=5000, step=120)
    settle(count, 4)
    assert c.locator("table").get_attribute("aria-label") == "deployctl commands"


def check_linter(page, settle):
    lt = page.locator(".pkit-linter")
    ta = lt.locator("[data-ll-input]")
    grade = lt.locator("[data-ll-grade]")
    rows = lt.locator("[data-ll-rows]")

    clock = ReactionClock(page)

    def result(action, text, expected, *, budget=0, previous=None):
        # A repeated grade only counts once the old rows have been replaced.
        condition = """({text, expected, previous}) =>
            (!previous || !previous.isConnected)
            && document.querySelector('[data-ll-input]').value === text
            && document.querySelector('[data-ll-grade]').textContent === expected
        """
        args = {"text": text, "expected": expected, "previous": previous}
        try:
            with clock:
                action()
                clock.expect(condition, args, budget=budget, step=120)
                # Start watching before timers resume. A wrong grade can
                # recover before the final stability check.
                watch = grade.evaluate_handle(
                    """(grade, expected) => {
                        let wrong = null;
                        const observer = new MutationObserver(() => {
                            if (grade.textContent !== expected)
                                wrong ??= grade.textContent;
                        });
                        observer.observe(grade, {
                            childList: true, characterData: true, subtree: true
                        });
                        return () => {
                            observer.disconnect();
                            return wrong;
                        };
                    }""",
                    expected,
                )
            settle(condition, args)
            wrong = watch.evaluate("read => read()")
        except (AssertionError, PlaywrightTimeoutError) as exc:
            raise AssertionError(
                f"For {text!r}, expected {expected}, saw input {ta.input_value()!r}, "
                f"grade {grade.text_content()!r} and results {rows.inner_text()!r}"
            ) from exc
        assert wrong is None, f"For {text!r}, expected {expected}, saw {wrong!r}"

    assert grade.text_content() == "no input"
    result(
        lambda: ta.fill("Updated stuff."), "Updated stuff.", "1 failing", budget=5000
    )
    assert (
        lt.locator(".badge.fail").count() == 1
        and lt.locator(".badge.warn").count() == 1
    )
    assert "Start with feat:" in rows.inner_text()
    # Same verdict on every keystroke, even with a /g rule (stateful lastIndex)
    for text in ["fix: a.", "fix: ab.", "fix: abc."]:
        previous = lt.locator(".pkit-ll-row").first.element_handle()
        result(
            partial(ta.fill, text), text, "warnings only", budget=200, previous=previous
        )
    result(lt.locator('[data-act="example"]').click, LINTER["example"], "all clear")
    result(lt.locator('[data-act="clear"]').click, "", "no input")


def check_playground(page, settle):
    pg = page.locator(".pkit-pg2")
    left, right = pg.locator("[data-p2-left]"), pg.locator("[data-p2-right]")
    assert left.input_value() == "env = 'staging'" and right.input_value() == "1 node"
    pg.locator(".pkit-p2-preset", has_text="prod").click()
    assert left.input_value() == "env = 'prod'" and right.input_value() == "3 nodes"
    assert "PROD-NOTE" in pg.locator("[data-p2-note]").inner_text()
    assert "active" in pg.locator(".pkit-p2-preset", has_text="prod").get_attribute(
        "class"
    )
    edited = "text => document.querySelector('[data-p2-left]').value === text"
    with ReactionClock(page) as clock:
        left.fill("env = 'mine'")
        clock.expect(edited, "env = 'mine'")
    settle(edited, "env = 'mine'")


def heading_near_top(hid):
    """JS expression: true once heading `hid` sits near the top of the viewport."""
    return (
        f"(() => {{ const r = document.getElementById('{hid}')"
        ".getBoundingClientRect(); return r.top >= 0 && r.top < 200; })()"
    )


def check_tutorial_cards(page, settle):
    cards = page.locator(".pkit-tc-card")
    assert cards.count() == 2
    with ReactionClock(page) as clock:
        cards.nth(1).click()
        clock.native("location.hash === '#command-reference'")
        clock.native(heading_near_top("command-reference"))
        cards.nth(0).scroll_into_view_if_needed()
        cards.nth(0).focus()
        page.keyboard.press("Enter")
        clock.native("location.hash === '#rolling-back'")
    settle("location.hash === '#rolling-back'")


def check_diagram(page, settle):
    d = page.locator(".pkit-arch-diagram")
    assert d.locator(".pkit-ad-layer").count() == 3
    with ReactionClock(page) as clock:
        d.locator(".pkit-ad-layer-btn", has_text="API").click()
        dimmed = d.locator(".pkit-ad-layer.dimmed")
        assert dimmed.count() == 2
        clock.native(
            "parseFloat(getComputedStyle("
            "document.querySelector('.pkit-ad-layer.dimmed')).opacity) < 0.6",
            transition=(".pkit-ad-layer.dimmed", "opacity"),
        )
        d.locator(".pkit-ad-layer-btn", has_text="All").click()
        assert dimmed.count() == 0
        tooltip = (".pkit-ad-tooltip", "opacity")
        tip_opacity = (
            "getComputedStyle(document.querySelectorAll('.pkit-ad-tooltip')[2]).opacity"
        )
        clock.native(f"{tip_opacity} === '0'", transition=tooltip)
        d.locator(".pkit-ad-chip", has_text="gateway").hover()
        clock.native(f"{tip_opacity} === '1'", transition=tooltip)
        page.mouse.move(0, 0)
        d.locator(".pkit-ad-chip", has_text="postgres").focus()  # keyboard users
        focused = (
            "getComputedStyle(document.querySelectorAll('.pkit-ad-tooltip')[3]).opacity"
            " === '1'"
        )
        clock.native(focused, transition=tooltip)
    settle(focused)


def check_toc(page, settle):
    link = page.locator('.toc a[href="#command-reference"]')
    with ReactionClock(page) as clock:
        link.click()
        clock.native("location.hash === '#command-reference'")
        clock.native(heading_near_top("command-reference"))
        # Both scrollspy updates originally had 3 s. The observer should
        # run on native intersection delivery with zero timer delay.
        clock.native(
            "document.querySelector('.toc a.active')"
            " && document.querySelector('.toc a.active')"
            ".getAttribute('href') === '#command-reference'",
            budget=3000,
        )
        page.locator('.toc a[href="#architecture"]').click()
        clock.native(
            "document.querySelector('.toc a.active').getAttribute('href')"
            " === '#architecture'",
            budget=3000,
        )
        # Heading permalink
        page.locator("#rolling-back a.anchor").click()
        clock.native("location.hash === '#rolling-back'")
    settle("location.hash === '#rolling-back'")


def check_mobile_toc(page, settle):
    page.set_viewport_size({"width": 600, "height": 800})
    toc = page.locator("#toc")
    assert not toc.is_visible()
    with ReactionClock(page) as clock:
        page.locator("#toc-toggle").click()
        assert toc.is_visible()
        toc.locator('a[href="#appendix"]').click()
        assert not toc.is_visible()
        clock.native("location.hash === '#appendix'")
    settle("location.hash === '#appendix'")


def check_theme(page, settle):
    theme = """({mode, label, color}) =>
        document.documentElement.dataset.theme === mode
        && document.querySelector('#theme-label').textContent === label
        && getComputedStyle(document.body).backgroundColor === color
    """
    assert page.locator("#theme-label").inner_text() == "Auto"
    clock = ReactionClock(page)
    selected = """({mode, label}) =>
        document.documentElement.dataset.theme === mode
        && document.querySelector('#theme-label').textContent === label"""
    light = {"mode": "light", "label": "Light", "color": "rgb(255, 255, 255)"}
    dark = {"mode": "dark", "label": "Dark", "color": "rgb(11, 15, 26)"}
    for state in (light, dark):
        with clock:
            page.locator("#theme-toggle").click()
            clock.expect(selected, state)
            budget = 0 if state is light else 300
            clock.native(
                theme, state, budget=budget, transition=("body", "background-color")
            )
        settle(theme, state, ms=300)
    with clock:
        page.reload()
        clock.expect(selected, dark)
    settle(theme, dark)
    with clock:
        page.locator("#theme-toggle").click()
        clock.expect(selected, {"label": "Auto"})
    settle(selected, {"label": "Auto"})


def check_copy_code(page, settle):
    pre = page.locator("#page-content pre", has_text="deployctl rollback")
    pre.hover()
    btn = pre.locator(".copy-btn")
    with ReactionClock(page) as clock:
        btn.click()
        clock.native(
            "document.querySelector('#page-content pre .copy-btn.copied') !== null"
        )
    settle("document.querySelector('#page-content pre .copy-btn.copied') !== null")
    assert "Copied" in btn.inner_text()
    clip = page.evaluate("navigator.clipboard.readText()")
    assert clip.strip() == "deployctl rollback --to previous", repr(clip)


def check_sortable_table(page, settle):
    table = page.locator(
        "#page-content > .table-wrap table, #page-content table:not(.pkit-cmd-table)"
    ).first

    def first_col():
        cells = table.locator("tbody tr td:first-child").all_inner_texts()
        return [c.strip() for c in cells]

    assert first_col() == ["--env", "--dry-run", "--apply"]
    with ReactionClock(page):
        table.locator("th", has_text="Flag").click()
        assert first_col() == ["--apply", "--dry-run", "--env"]
        table.locator("th", has_text="Flag").click()
        assert first_col() == ["--env", "--dry-run", "--apply"]
    settle(
        """table => [...table.querySelectorAll('tbody tr td:first-child')]
        .map(c => c.innerText.trim()).join(',') === '--env,--dry-run,--apply'""",
        table.element_handle(),
    )
    assert first_col() == ["--env", "--dry-run", "--apply"]


def check_page_search(page, settle):
    content = page.locator("#page-content")
    before = content.text_content()
    page.keyboard.press("/")
    assert page.evaluate("document.activeElement.id") == "page-search", (
        "/ did not focus the filter"
    )
    with ReactionClock(page) as clock:
        page.keyboard.type("rollback")
        clock.expect(
            "document.querySelectorAll('#page-content .search-hit').length > 0",
            budget=5000,
            step=80,
        )
        assert content.text_content() == before, "highlighting changed the page text"
        assert page.locator(".search-hit").first.inner_text().lower() == "rollback"
        assert (
            page.locator(
                "#page-content table:not(.pkit-cmd-table) tbody tr:visible"
            ).count()
            == 0
        )  # flag table has no hit
        page.keyboard.press("Escape")
        clock.expect(
            "document.querySelectorAll('#page-content .search-hit').length === 0"
        )
        assert content.text_content() == before
        page.locator("#page-search").fill("qqqxyz")
        clock.expect(
            "document.querySelector('#no-results').offsetHeight > 0",
            budget=5000,
            step=80,
        )
    settle(
        "() => document.querySelector('#no-results').getBoundingClientRect().height > 0"
    )
    page.locator("#no-results").wait_for(state="visible")


def check_details_and_callout(page, settle):
    det = page.locator("#page-content details")
    hidden = det.locator("p", has_text="HIDDEN-DETAIL")
    assert not hidden.is_visible()
    det.locator("summary").click()
    assert hidden.is_visible()
    callout = page.locator(".callout")
    assert callout.count() == 1 and "Read the" in callout.inner_text()
    assert "[TIP]" not in callout.inner_text()
    link = callout.locator('a[href="#command-reference"]')
    assert link.count() == 1, "callout lost its inline link"
    with ReactionClock(page) as clock:
        link.click()
        clock.native("location.hash === '#command-reference'")
    settle("location.hash === '#command-reference'")


def search_hit(page, clock, query, title):
    page.locator("#docs-search").fill(query)
    clock.expect(
        """title => [...document.querySelectorAll('#docs-search-results a')]
        .some(link => link.innerText.includes(title) && link.offsetHeight)""",
        title,
        budget=3000,
        step=60,
    )
    hit = page.locator("#docs-search-results a", has_text=title)
    assert hit.is_visible()
    return hit


def check_search_widget(page, settle):
    """index.html (batch mode): cross-page search over search.json."""
    with ReactionClock(page) as clock:
        search_hit(page, clock, "rollback", "Deployment reference")
        search_hit(page, clock, "project", "Project docs")
        hit = search_hit(page, clock, "roll", "Deployment reference")
        hit.click()
        page.wait_for_url("**/widgets.html")
        assert page.locator(".page-header h1").inner_text() == "Deployment reference"
    settle(
        "() => document.querySelector('.page-header h1')"
        ".innerText === 'Deployment reference'"
    )


def check_search_widget_single(page, settle):
    """widgets.html (single-page render next to search.json) can search too."""
    with ReactionClock(page) as clock:
        search_hit(page, clock, "project", "Project docs")
    settle("""() => [...document.querySelectorAll('#docs-search-results a')]
        .some(link => link.innerText.includes('Project docs') && link.offsetHeight)""")


CHECKS = [
    ("comparison-tabs", "widgets", check_tabs),
    ("before-after-slider", "widgets", check_slider),
    ("chooser-quiz", "widgets", check_quiz),
    ("terminal-simulator", "widgets", check_terminal),
    ("command-cheatsheet", "widgets", check_cheatsheet),
    ("live-linter", "widgets", check_linter),
    ("playground-2col", "widgets", check_playground),
    ("tutorial-cards", "widgets", check_tutorial_cards),
    ("architecture-diagram", "widgets", check_diagram),
    ("search-widget (batch index)", "index", check_search_widget),
    ("search-widget (single render)", "widgets", check_search_widget_single),
    ("toc + scrollspy + permalinks", "widgets", check_toc),
    ("mobile toc drawer", "widgets", check_mobile_toc),
    ("theme toggle", "widgets", check_theme),
    ("copy-code button", "widgets", check_copy_code),
    ("sortable table", "widgets", check_sortable_table),
    ("in-page filter", "widgets", check_page_search),
    ("details + callout", "widgets", check_details_and_callout),
]


def launch(p):
    """Playwright's pinned Chromium, else any Chromium already in the playwright
    cache (the pip package and the downloaded browser often differ in version)."""
    try:
        return p.chromium.launch()
    except Exception as exc:
        first_err = str(exc).splitlines()[0]
    cache = Path.home() / ".cache" / "ms-playwright"
    for exe in sorted(cache.glob("chromium*/chrome*/chrome*"), reverse=True):
        if exe.name in ("chrome", "chrome-headless-shell", "headless_shell"):
            try:
                return p.chromium.launch(executable_path=str(exe))
            except Exception:
                continue
    print(f"SKIP  test_interactive: chromium not available ({first_err})")
    return None


def watch_errors(page) -> list[str]:
    """Collect the console errors and uncaught exceptions the page raises."""
    errors: list[str] = []

    def on_console(msg):
        if msg.type == "error":
            errors.append(f"console: {msg.text}")

    page.on("console", on_console)
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    return errors


def run_checks(docs, checks, verbose):
    with sync_playwright() as p:
        browser = launch(p)
        if browser is None:
            return None
        failed = 0
        for name, pg, fn in checks:
            ctx = browser.new_context(viewport={"width": 1280, "height": 900})
            ctx.grant_permissions(["clipboard-read", "clipboard-write"])
            page = ctx.new_page()
            page.set_default_timeout(TIMEOUT_MS)
            errors = watch_errors(page)
            try:
                page.goto((docs / f"{pg}.html").as_uri())
                settle = partial(wait_for_stable, page, errors)
                fn(page, settle)
                assert not errors, "browser reported errors"
                with OUTPUT_LOCK:
                    print(f"  PASS  {name}")
            except Exception as exc:
                failed += 1
                msg = (
                    str(exc).strip().splitlines()[0]
                    if str(exc).strip()
                    else type(exc).__name__
                )
                if errors:
                    msg += " | " + "; ".join(errors)
                with OUTPUT_LOCK:
                    print(f"  FAIL  {name}: {msg}")
                    if verbose:
                        traceback.print_exc()
            finally:
                ctx.close()
        browser.close()
    return failed


def main() -> int:
    only = set(sys.argv[1:])
    with tempfile.TemporaryDirectory() as tmp:
        proj = Path(tmp)
        render(proj)
        docs = proj / "documentation"
        checks = [c for c in CHECKS if not only or any(o in c[0] for o in only)]
        # Overlap real settling time across independent pages. Each worker
        # owns its Playwright instance because the sync API is thread-local.
        workers = min(3, len(checks)) or 1
        with ThreadPoolExecutor(max_workers=workers) as pool:
            jobs = [
                pool.submit(run_checks, docs, checks[i::workers], "-v" in only)
                for i in range(workers)
            ]
            results = [job.result() for job in jobs]
        if all(n is None for n in results):
            return 0
        assert None not in results, "Chromium failed to launch for some checks"
        failed = sum(results)
    passed = len(CHECKS) - failed if not only else "?"
    print(f"\ntest_interactive: {passed} pass, {failed} fail")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
