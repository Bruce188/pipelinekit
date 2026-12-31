"""Local project policy, shared by worktrees. Run with --help for switches."""

import argparse
import fnmatch
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

KEY = "pipelinekit.roles"
WRITERS = ("planner", "builder", "fixer")
RULES = ("paths", "labels", "types", "critical")
TIMINGS = ("per-step", "per-deploy", "per-plan")
MODELS = ("opus", "astra", "fable")


def settings():
    p = subprocess.run(["git", "config", "--local", "--get", KEY], capture_output=True)
    if p.returncode == 1:
        return {}
    if p.returncode:
        raise ValueError("cannot read project settings")
    config = json.loads(p.stdout)
    if not isinstance(config, dict):
        raise ValueError("invalid project settings")
    for key in RULES:
        values = config.get(key, [])
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise ValueError(f"invalid {key} rules")
    for group in ("ordinary", "important"):
        resolve(config, group)
    return config


def at_limit():
    home = Path(os.environ.get("CLAUDE_HOME") or Path.home() / ".claude")
    try:
        data = json.loads((home / "state/astra-limit.json").read_bytes())
        return isinstance(data, dict) and float(data.get("until", 0)) > time.time()
    except (OSError, ValueError, TypeError):
        return False


def fallback(p, limited):
    roles = p["roles"]
    if "astra" not in roles.values() and "astra" not in roles["judges"]:
        return
    limited = limited or at_limit()
    if not limited and shutil.which("codex"):
        return
    p["fallback"] = "Codex at limit" if limited else "Codex missing"
    p["preset"] = "claude"
    for k in WRITERS:
        if roles[k] == "astra":
            roles[k] = "opus"
    roles["judges"] = ["opus"]


def resolve(config, group, limited=False):
    opts = config.get(group, {})
    if not isinstance(opts, dict):
        raise ValueError("invalid project group")
    timing = opts.get("timing", "per-step")
    if timing not in TIMINGS:
        raise ValueError("invalid final timing")
    if timing == "per-plan" and opts.get("no_live_deploys") is not True:
        raise ValueError("per-plan requires --no-live-deploys between steps")
    for key in ("lines", "steps"):
        if type(config.get(key, 1)) is not int or config.get(key, 1) < 1:
            raise ValueError("batch limits must be positive integers")
    preset = opts.get(
        "preset", "astra" if config or shutil.which("codex") else "claude"
    )
    if preset == "astra-full" or opts.get("final") == "astra":
        raise ValueError(
            "Astra final judging (astra-full) requires a passed #440 result"
        )
    if preset not in ("astra", "claude"):
        raise ValueError("unknown preset")
    astra = preset == "astra"
    first = "astra" if astra else "opus"
    roles = dict(
        planner=first,
        builder=first,
        fixer="opus",
        judges=["astra", "opus"] if astra else ["opus"],
        final="fable",
    )
    for key in roles:
        if key in opts:
            roles[key] = opts[key]
    judges = roles["judges"]
    if (
        not isinstance(judges, list)
        or not judges
        or not all(isinstance(j, str) for j in judges)
        or len(set(judges)) != len(judges)
        or not set(judges) <= {"astra", "opus"}
    ):
        raise ValueError("judges must be opus, astra or both")
    if any(roles[k] not in MODELS for k in (*WRITERS, "final")):
        raise ValueError("unknown role model")
    policy = {"preset": preset, "roles": roles, "group": group}
    policy.update(timing=timing, explicit="timing" in opts)
    fallback(policy, limited)
    return policy


def describe(config, groups=("ordinary", "important")):
    for group in groups:
        p = resolve(config, group)
        roles = " ".join(
            f"{k}={','.join(v) if isinstance(v, list) else v}"
            for k, v in p["roles"].items()
        )
        note = f" ({p['fallback']})" if "fallback" in p else ""
        timing = p["timing"]
        if group == "ordinary" and not p["explicit"]:
            timing += " (conditional)"
        yield f"{group}: {p['preset']}{note} {roles} timing={timing}"
    yield "important rules: " + (
        " ".join(
            f"{k}={','.join(config[k])}"
            for k in RULES
            if k != "critical" and config.get(k)
        )
        or "none"
    )


def matches(paths, patterns):
    return next(
        (
            path
            for path in paths
            if any(
                fnmatch.fnmatchcase(
                    path.lower(), pat + "*" if pat.endswith("/") else pat
                )
                for pat in patterns
            )
        ),
        None,
    )


def github(*args):
    try:
        p = subprocess.run(["gh", *args], capture_output=True, timeout=10)
        if p.returncode and b"no pull requests found" in p.stderr:
            return {}
        p.check_returncode()
        return json.loads(p.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        raise ValueError("cannot check important PR metadata") from e


def important(config, paths):
    hit = matches(paths, config.get("paths", []))
    if hit:
        return f"paths: {hit}"
    if config.get("labels") or config.get("types"):
        pr = github("pr", "view", "--json", "labels,closingIssuesReferences")
        for label in pr.get("labels", []):
            name = label["name"].lower()
            if name in config.get("labels", []):
                return f"labels: {name}"
        if config.get("types"):
            for issue in pr.get("closingIssuesReferences", []):
                number = int(issue["number"])
                info = github("api", f"repos/{{owner}}/{{repo}}/issues/{number}")
                name = (info.get("type") or {}).get("name", "").lower()
                if name in config["types"]:
                    return f"types: {name}"
    return ""


def recheck(policy, paths):
    if policy.get("group") == "ordinary" and important(policy.get("rules", {}), paths):
        raise ValueError("the change now matches the important rules")


def start(kind, ctx, base, panel, switches, args):
    from loop_start import Exit, changed_rows, clean, say

    try:
        config = settings()
        if not config and ("Second family" in switches or not shutil.which("codex")):
            return {}
        paths = (
            [r[0] for r in changed_rows(ctx, base)[0]]
            if kind == "build"
            else args.select or []
        )
        why = important(config, paths)
        p = resolve(config, "important" if why else "ordinary")
    except ValueError as e:
        raise Exit(2, f"Refused: {e}. Next: check loop_project.py.") from None
    p["rules"] = {k: config[k] for k in RULES if config.get(k)}
    p["critical"] = config.get("critical", [])
    p["plan"] = args.plan_id or args.plan_loop or ""
    if kind == "build" and p["timing"] == "per-plan" and not p["plan"]:
        raise Exit(2, "Refused: per-plan needs --plan-id or --plan-loop.")
    if args.fix_batch:
        p["fix_batch"] = args.fix_batch
    p["reason"] = clean(why or "ordinary")
    judges = p["roles"]["judges"]
    if "codex" in panel:
        panel.remove("codex")
        switches.pop("Second family", None)
    if "opus" not in judges:
        panel.clear()
    if "astra" in judges:
        panel.append("codex")
    say(f"Preset: {p['preset']} ({p['reason']}) {p.get('fallback', '')}")
    return {"project": p}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--select", nargs="*", help="planned paths to classify")
    parser.add_argument("--important", action="store_true", help="edit important roles")
    parser.add_argument("--preset", choices=("astra", "claude", "astra-full"))
    parser.add_argument("--timing", choices=TIMINGS)
    parser.add_argument("--no-live-deploys", action="store_true", default=None)
    parser.add_argument("--steps", type=int)
    parser.add_argument("--lines", type=int)
    for name in (*WRITERS, "final"):
        parser.add_argument("--" + name, choices=MODELS)
    for name in ("judges", *RULES):
        parser.add_argument("--" + name, help="comma-separated list")
    args = vars(parser.parse_args())
    paths = args.pop("select")
    group = "important" if args.pop("important") else "ordinary"
    try:
        config = settings()
        if any(v is not None for v in args.values()):
            opts = config.setdefault(group, {})
            if args["preset"]:
                for key in (*WRITERS, "judges", "final"):
                    opts.pop(key, None)
            for k, v in args.items():
                if v is not None:
                    if k in (*RULES, "judges"):
                        v = [s.strip().lower() for s in v.split(",") if s.strip()]
                    (config if k in (*RULES, "steps", "lines") else opts)[k] = v
            resolve(config, group)
            subprocess.run(
                ["git", "config", "--local", KEY, json.dumps(config)], check=True
            )
        if paths is not None:
            selected = "important" if important(config, paths) else "ordinary"
            print(next(describe(config, [selected])))
            return
        for line in describe(config):
            print(line)
    except ValueError as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
