"""A cloud session for the tests of `ship.py merge`: GitHub over REST only.

The stand-in gh refuses every `gh pr`, `gh issue`, `gh repo` and `gh label`
command the way a cloud session is refused, and answers `gh api` from
state.json and from the bare repository that plays the remote. A merge through
it really moves the base branch there, so two sessions can race for it.
Nothing reaches the network.
"""

import copy
import json

from ship_fixtures import BRANCH, Sandbox

SAID = (
    "HTTP 403: GitHub GraphQL is not available from Claude Code sessions; use the "
    "REST API (gh api repos/{owner}/{repo}/...). (https://api.github.com/graphql)"
)
OTHER = "feat/2-other"

CLOUD_GH = r"""#!/usr/bin/env python3
import fcntl
import json
import os
import re
import subprocess
import sys
from urllib.parse import unquote

d = os.environ["FAKE_GH"]
args = sys.argv[1:]
with open(os.path.join(d, "calls.jsonl"), "a") as f:
    f.write(json.dumps(args) + "\n")
store = os.path.join(d, "state.json")
held = open(os.path.join(d, "lock"), "w")
fcntl.flock(held, fcntl.LOCK_EX)
with open(store) as f:
    state = json.load(f)
if state.get("hooks"):
    held.close()


def save():
    with open(store, "w") as f:
        json.dump(state, f)


def git(*more, check=True):
    done = subprocess.run(["git", "-C", state["origin"], *more],
                          capture_output=True, text=True)
    if check and done.returncode:
        sys.exit("fake gh: git " + " ".join(more) + ": " + done.stderr)
    return done.stdout.strip() if not done.returncode else ""


def tip(branch):
    return git("rev-parse", "-q", "--verify", "refs/heads/" + branch, check=False)


def answer(data):
    print(json.dumps(data))
    sys.exit()


def refuse(code, message, **more):
    print(json.dumps({"message": message, "status": str(code), **more}))
    sys.exit(f"gh: {message} (HTTP {code})")


if args[:2] == ["run", "list"]:  # gh reads the runs over REST by itself
    branch = args[args.index("--branch") + 1]
    result = state.get("run_results", {}).get(branch, "success")
    answer([{"databaseId": 9, "headSha": tip(branch), "status": "completed",
             "conclusion": result, "url": "https://example.test/9"}])
if args[0] != "api":
    sys.exit(state["said"])

path, method, fields, rest = "", "GET", {}, args[1:]
while rest:
    word = rest.pop(0)
    if word in ("-X", "--method"):
        method = rest.pop(0)
    elif word in ("-f", "-F", "--raw-field"):
        name, _, value = rest.pop(0).partition("=")
        fields[name] = value
    elif word == "--input":
        with open(rest.pop(0), encoding="utf-8") as f:
            fields = json.load(f)
    elif word == "--jq":
        rest.pop(0)
    else:
        path = word
if path == "user":
    if "--jq" in args:
        print("me")
        sys.exit()
    answer({"login": "me"})
path = path.replace("repos/{owner}/{repo}", "repos/o/r")
path, _, query = path.partition("?")
query = dict(x.split("=", 1) for x in query.split("&") if x)
key = path.removeprefix("repos/o/r").strip("/")
with open(os.path.join(d, "rest.jsonl"), "a") as f:
    f.write(json.dumps([method, key, fields]) + "\n")

seen = state.setdefault("seen", {})
seen[f"{method} {key}"] = n = seen.get(f"{method} {key}", 0) + 1
save()
for hook in state.get("hooks", []):  # another session, at this very moment
    if hook["at"] == f"{method} {key}" and hook.get("n", 1) == n:
        done = subprocess.run(hook["run"], cwd=hook.get("cwd"),
                              stdout=subprocess.PIPE, text=True)
        if "capture" in hook:
            with open(hook["capture"], "w") as out:
                json.dump([done.returncode, done.stdout], out)
        else:
            done.check_returncode()
        with open(store) as f:
            state = json.load(f)
for rule in state.get("answers", []):  # what GitHub says instead
    if re.fullmatch(rule["at"], f"{method} {key}") and rule.get("n", n) == n:
        if rule.get("code"):
            refuse(rule["code"], rule["message"])
        answer(rule["data"])
if "page" in query and int(query["page"]) > 1:
    answer([])

pulls = state["pulls"]


def shown(pr):
    head, base = tip(pr["head"]), pr["base"]
    if pr["state"] == "closed":
        head = pr["merged_head"]
    of = {"full_name": "o/r", "default_branch": "main"}
    ready = state.get("mergeable_state", "clean")
    return {
        "number": pr["number"], "html_url": f"https://github.com/o/r/pull/{pr['number']}",
        "title": pr["title"], "body": pr["body"], "state": pr["state"],
        "draft": pr["draft"], "merged": bool(pr.get("merged_at")),
        "merged_at": pr.get("merged_at"),
        "merge_commit_sha": pr.get("merge_commit_sha"),
        "head": {"ref": pr["head"], "sha": head, "repo": pr.get("head_repo", of)},
        "base": {"ref": base, "sha": tip(base), "repo": of},
        "user": {"login": pr["user"]}, "labels": pr.get("labels", []),
        "mergeable": True, "mergeable_state": "draft" if pr["draft"] else ready,
        "requested_reviewers": pr.get("asked", []), "requested_teams": [],
    }


def merge(pr):
    head, base = tip(pr["head"]), tip(pr["base"])
    if fields.get("sha") != head:
        refuse(409, "Head branch was modified. Review and try the merge again.")
    if pr["state"] != "open" or pr["draft"]:
        refuse(405, "Pull Request is not mergeable")
    tree = git("merge-tree", "--write-tree", base, head)
    how = fields["merge_method"]
    parents = ["-p", base] + (["-p", head] if how == "merge" else [])
    title = fields.get("commit_title") or f"Merge pull request #{pr['number']}"
    made = git("-c", "user.name=G", "-c", "user.email=g@example.com",
               "commit-tree", tree, *parents, "-m", title)
    git("update-ref", "refs/heads/" + pr["base"], made)
    pr.update(state="closed", merged_at="now", merged_head=head,
              merge_commit_sha=made)
    save()
    if state.get("lose_answer"):
        sys.exit("gh: Bad Gateway (HTTP 502)")
    answer({"sha": made, "merged": True, "message": "Pull Request successfully merged"})


if key == "":
    answer({"full_name": "o/r", "default_branch": "main", "allow_merge_commit": True,
            "allow_squash_merge": True, "allow_rebase_merge": False,
            "permissions": {"push": True, "pull": True}, **state.get("repo_over", {})})
if key == "pulls":
    found = [shown(p) for p in pulls.values()]
    want = query.get("state", "open")
    found = [p for p in found if want in ("all", p["state"])]
    if "head" in query:
        name = unquote(query["head"]).partition(":")[2]
        found = [p for p in found if p["head"]["ref"] == name]
    if "base" in query:
        found = [p for p in found if p["base"]["ref"] == unquote(query["base"])]
    for p in found:
        p.pop("mergeable_state")
    answer(found)
m = re.fullmatch(r"pulls/(\d+)(?:/(.*))?", key)
if m and m[1] in pulls:
    pr, tail = pulls[m[1]], m[2]
    if tail is None and method == "GET":
        answer(shown(pr))
    if tail is None and method == "PATCH":
        pr.update({k: v for k, v in fields.items() if k in ("body", "base")})
        save()
        answer(shown(pr))
    if tail == "reviews":
        answer(state.get("reviews", []))
    if (method, tail) == ("PUT", "merge"):
        merge(pr)
    if (method, tail) == ("PUT", "update-branch"):
        answer({"message": "Updating pull request branch."})
    if (method, tail) == ("POST", "ccr/ready_for_review"):
        pr["draft"] = False
        save()
        sys.exit()
    if (method, tail) == ("POST", "ccr/convert_to_draft"):
        pr["draft"] = True
        save()
        sys.exit()
m = re.fullmatch(r"issues/(\d+)(?:/(.*))?", key)
if m:
    number, tail = m[1], m[2]
    if tail == "timeline":
        answer([{"event": e} for e in state.get("timeline", {}).get(number, [])])
    if tail == "labels" and method == "POST":
        pulls[number].setdefault("labels", []).extend(
            {"name": x} for x in fields["labels"])
        save()
        answer(pulls[number]["labels"])
    if tail == "comments":
        answer([] if method == "GET" else
               {"html_url": f"https://github.com/o/r/issues/{number}#issuecomment-1"})
    issue = state["issues"].get(number)
    if tail is None and number in pulls:
        answer({"number": int(number), "state": pulls[number]["state"],
                "pull_request": {"merged_at": pulls[number].get("merged_at")}})
    if tail is None and issue:
        answer({"number": int(number), "title": "x", "labels": [], **issue})
if key == "issues":
    answer([] if method == "GET" else {"html_url": "https://github.com/o/r/issues/99"})
if key == "labels" and method == "POST":
    answer({"name": fields["name"]})
m = re.fullmatch(r"commits/([0-9a-f]{40})/(check-runs|status)", key)
if m:
    runs = state.get("checks", [["lint", "completed", "success"]])
    names = ("name", "status", "conclusion")
    answer({"check_runs": [dict(zip(names, r), head_sha=m[1]) for r in runs],
            "total_count": len(runs)}
           if m[2] == "check-runs" else
           {"statuses": [], "sha": m[1], "state": "pending", "total_count": 0})
if key.startswith("rules/branches/"):
    answer(state.get("rules", []))
m = re.fullmatch(r"branches/([^/]+)(/protection)?", key)
if m:
    found = state.get("protection")
    if not m[2]:
        answer({"name": unquote(m[1]), "protected": found is not None})
    if isinstance(found, dict):
        answer(found)
    refuse(403, "Resource not accessible by integration")
locks = state.setdefault("locks", {})
objects = state.setdefault("objects", {})
if key == "git/commits" and method == "POST":
    import hashlib
    sha = hashlib.sha1(json.dumps(fields).encode()).hexdigest()
    objects[sha] = {**fields, "sha": sha, "tree": {"sha": fields["tree"]}}
    save()
    answer(objects[sha])
if key.startswith("git/commits/"):
    sha = key.split("/")[-1]
    if sha in objects:
        answer(objects[sha])
    answer({"sha": sha, "tree": {"sha": git("rev-parse", sha + "^{tree}")}})
if key == "git/refs" or key.startswith(("git/ref/ship-locks/", "git/refs/ship-locks/")):
    ref = fields.get("ref") or "refs/" + key.split("/", 2)[2]
    if method == "POST" and ref in locks:
        refuse(422, "Reference already exists")
    if method == "PATCH":
        assert not fields.get("force")
        if objects[fields["sha"]]["parents"] != [locks[ref]]:
            refuse(422, "Not a fast forward")
    if method != "GET":
        locks[ref] = fields["sha"]
        save()
    if ref not in locks:
        refuse(404, "Not Found")
    answer({"ref": ref, "object": {"sha": locks[ref], "type": "commit"}})
if key.startswith("git/ref/heads/"):
    sha = tip(unquote(key.removeprefix("git/ref/heads/")))
    if sha:
        answer({"object": {"sha": sha, "type": "commit"}})
refuse(404, "Not Found")
"""


class Cloud(Sandbox):
    """One cloud session: a checkout, and GitHub over REST only."""

    def __init__(self, tmp):
        super().__init__(tmp)
        (tmp / "bin/gh").write_text(CLOUD_GH)
        self.git("remote", "set-head", "origin", "main")

    def state(self, **over):
        state = {
            "origin": str(self.tmp / "origin.git"),
            "said": SAID,
            "pulls": {"7": self.pull()},
            "issues": {
                "1": {"state": "open", "body": "- [x] it works"},
                "2": {"state": "open", "body": "- [x] it works"},
            },
        }
        state.update(over)
        (self.fake / "state.json").write_text(json.dumps(state))

    def pull(self, **over):
        return {
            "number": 7,
            "title": "feat: thing",
            "body": "Closes #1",
            "state": "open",
            "draft": False,
            "head": BRANCH,
            "base": "main",
            "user": "me",
            **over,
        }

    def now(self):
        """GitHub as it is after the calls so far."""
        return json.loads((self.fake / "state.json").read_text())

    def add(self, **more):
        """Change what GitHub says, and keep the rest."""
        (self.fake / "state.json").write_text(json.dumps({**self.now(), **more}))

    def ready(self, **over):
        """Judged and tested, with GitHub as `over` says."""
        self.passed()
        if over:
            self.state(**over)
        (self.fake / "rest.jsonl").unlink(missing_ok=True)

    def merge(self, *args, code=0, **env):
        done = self.ship("merge", "--stay", "--grace", "0", "--timeout", "2",
                         *args, **env)  # fmt: skip
        assert "Traceback" not in done.stderr, done.stderr
        assert done.returncode == code, done.stdout + done.stderr
        return done

    def rest(self):
        log = self.fake / "rest.jsonl"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines()]

    def writes(self):
        """Changes to pull requests and issues, excluding lock operations."""
        return [
            f"{how} {key}"
            for how, key, _ in self.rest()
            if how != "GET" and not key.startswith("git/")
        ]

    def merges(self):
        """The fields of each merge that was asked for."""
        return [f for how, key, f in self.rest()
                if how == "PUT" and key.endswith("/merge")]  # fmt: skip

    def remote(self, name="main"):
        return self.git("rev-parse", name, cwd=self.tmp / "origin.git")

    def push_to_main(self, name="z.txt", at="main"):
        """The command with which somebody else moves the base."""
        script = self.tmp / f"move-{name}.sh"
        clone = self.tmp / f"clone-{name}"
        script.write_text(
            f"set -e\ngit clone -q '{self.tmp}/origin.git' '{clone}'\ncd '{clone}'\n"
            f"git checkout -q {at}\necho x > {name}\ngit add {name}\n"
            f"git commit -q -m 'feat: elsewhere'\ngit push -q origin HEAD:main\n"
        )
        return ["bash", str(script)]

    def second(self):
        """A second session with its own checkout, branch and pull request #8."""
        other = copy.copy(self)
        other.work = self.tmp / "work2"
        self.git("clone", "-q", str(self.tmp / "origin.git"), str(other.work),
                 cwd=self.tmp)  # fmt: skip
        other.git("checkout", "-q", "-b", OTHER)
        (other.work / "other.txt").write_text("x\n")
        other.git("add", "other.txt")
        other.git("commit", "-q", "-m", "feat: other")
        other.git("push", "-q", "-u", "origin", OTHER)
        pulls = self.now()["pulls"]
        pulls["8"] = self.pull(number=8, head=OTHER, title="feat: other",
                               body="Closes #2")  # fmt: skip
        self.add(pulls=pulls)
        return other
