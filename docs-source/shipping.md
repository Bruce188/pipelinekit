---
diataxis: reference
---

# Shipping a pull request

With the kit installed, Claude finishes and merges the pull requests it opens rather than handing them to you. The `ship` skill (`/ship`) describes the loop; `claude/skills/ship/ship.py` holds the merge conditions.

<div data-snippet="tutorial-cards">
<script type="application/json">
[
  {"anchor": "the-merge-gates", "title": "A gate failed", "desc": "Find the gate from ship.py status and check what it needs."},
  {"anchor": "the-release-gate", "title": "A fix looks like a release", "desc": "Check the branch name, title and files that can trigger a hold."},
  {"anchor": "updating-a-stack", "title": "A stack fell behind", "desc": "Bring in the base changes from the bottom pull request up."},
  {"anchor": "what-stays-yours", "title": "The pull request needs an owner", "desc": "Find the decision behind a needs-owner label and how to resume."}
]
</script>
</div>

## How it works

1. The issue lists acceptance criteria as a checklist.
2. Claude builds the change, brings in its base, runs the project's tests and opens a draft pull request.
3. `ship.py green` runs the `green` gate.
4. `ship.py prepare` keeps the test reports out of git, and a fresh agent, given the criteria and the running build but not the code or the builder's notes, tests the change against each checklist item: a web page with Playwright, a command-line tool or installer in a throwaway directory, an API started and called, a change with nothing user-visible through the test suite and the affected path. A test the session ran itself does not count.
5. Findings are fixed, each bug with a regression test, and the test runs again until it passes.
6. A finding from a pattern rather than a slip also gets its root cause fixed (the rule, hook, check or test that would have stopped it): in the same pull request when small, else as a new issue.
7. `ship.py record` notes the result and the items covered for the tested commit, and with a pass whether it is a release. A pass is refused while the tester's report holds a finding of `note` severity, or one called out of scope, that is neither fixed nor filed: a line of its own in the report says `F3: fixed` or `F3: filed as #N`.
8. The build is judged until it reaches 10 ([Plan, build, judge](skills.html#plan-build-judge)), or a small fix is recorded with `loop.py skip --reason`; a judge fix that changes the head is tested again.
9. `ship.py merge` waits for CI and merges if every gate below holds. A number (`ship.py merge 7`) must be the pull request of the checked-out branch; for another one it merges nothing.

## The merge gates

<details markdown="1">
<summary>Why did <code>judged</code> pass while <code>tested</code> failed after a new commit?</summary>

A finished build loop can cover an earlier commit. The acceptance test must pass on the current head. If a judge requested a fix, have a fresh tester check the updated build against the full issue checklist and record the result for that commit.

</details>

The three standard checks run in this order: green base, then acceptance, then review. Each stays on unless `Green base: off`, `Acceptance test: off` or `Combined test: off` stands on its own line in the base branch's `CLAUDE.md`; `/kit` lists those lines.

| Gate | Holds when |
|------|------------|
| `pr` | The branch has an open pull request |
| `own` | Your GitHub account opened it, not from a fork |
| `policy` | The project has not opted out. A project or user-level `CLAUDE.md` that is there but cannot be read, such as a named pipe, a folder, a file without read permission or a link to nothing, is named and stops the merge, since it may hold the opt-out line; it is opened without waiting, so it cannot hang the helper |
| `release` | It is not a release, which is (all below): a release, stage or version branch (`release/1.0`, `develop`, `staging`, `v2`, `chore/release-0.2.0`) into the default or another long-lived branch; the default branch into another; anything into a deploy branch (`production`, `prod-eu`, `gh-pages`), into `main` where another branch is the default, or into a branch neither the default nor a known working branch; a branch pull requests were merged into; a title naming a release or version; a diff that sets a version or changes a project release file; a test record saying it is one |
| `combined` | It is not a release, or `ship.py combined` passed on its head: it merges the release branch's open stacked pull requests on a throwaway local branch, never pushing, and runs the project's checks there (for the kit: an install into a temporary HOME and a probe of every hook) |
| `linked` | GitHub closes the issues this pull request resolves, or another branch is the base. When `Owner decides:` applies and the loop stops below 10, the pull request must also list the follow-up issues for open items. See [Issue links](installation.html#issue-links) |
| `criteria` | Every checklist item in the body of the issues this pull request closes is ticked or names its follow-up issue (`#M`, open and not one this merge closes; an open pull request counts too, while a closed issue, a merged pull request or a number gh cannot find fails the gate, and so does a number gh cannot answer for); a checklist in a comment does not count. Into the default branch, GitHub must list at least one issue the pull request closes, and a pull request that only does `Part of #N` is told to open an issue for that part and close it; into another branch, `Part of #N` alone passes. A number written on a criterion line does not change what the `tested` gate compares |
| `review` | No review is required, requested or asking for changes, and the pull request does not carry the `needs-owner` label, nor does an open owner issue name it or its branch: it stops there until the owner decides. A label with no owner issue may have been set by someone else, and the reason says so; an owner issue lookup that fails holds the merge |
| `current` | The local commit is the pull request's head and nothing tracked is uncommitted |
| `up-to-date` | The branch holds its [base](installation.html#up-to-date-with-the-base), with no conflict; behind, it names a rebase while the branch is not shared and a merge once it is |
| `green` | The latest CI run on the base branch's tip and on the head passed; a tip with no run fails and names `gh workflow run <workflow> --ref <branch>`; no remote or CI workflow passes before gh is called |
| `tested` | The last test record is a fresh tester's pass for exactly this commit, covering every checklist item (the reason names any missed), and the loop is not stuck; `Acceptance test: off` drops only the tester and checklist |
| `judged` | The branch's build loop ended in 10, a used budget or your accept on this commit or an earlier one, or `loop.py skip` recorded this commit; a loop waiting for you stops and asks, as does a loop stopped at its token budget (`spent`) and an open item of a kind the `Owner decides:` line names; `Judge loop: off` on the base branch or in your user-level `CLAUDE.md` passes and is named in the reason; the user-level file is read as the `policy` gate reads it, through a link, and one it cannot read stops the merge and points to the `policy` gate, which names it. A finished loop fails while an item it left open, an item waiting for you (its last `changes.md` row is `owner`), a follow-up or a decision for later (a `Later:` line of `questions.md` without an `Issue: #N` line) has no issue number. Limits: [The judge loop](installation.html#the-judge-loop) |
| `stack` | Outside a judged stack it always holds, unless a judge loop record in `docs/loops/*/build/` cannot be read (damaged, a link or over the loop's size cap): that fails it until the record is repaired or moved away. In one: the stack's last round is counted, no item is open on this pull request or on one below it (once the loop ended done, at its budget or accepted, the items left are follow-up issues and do not hold it), no commit came on its branch since that round other than merges and commits of its base, and the pull request below it, in its own stack or in the stack it is based on, merged first |
| `ci` | Every check finished and passed; with no check at all, only where no workflow runs on pull requests or on pushes to the branch, or with `--allow-no-checks`. The `on:` block of each workflow decides, with its branch filters: `branches` and `branches-ignore` of a pull request trigger are read against the pull request's base, those of a push trigger against its branch, and a push trigger with only `tags` does not count; a word in a comment does not count. Path filters (`paths`, `paths-ignore`) are not read: a workflow limited to some paths counts even for a change outside them, and `--allow-no-checks` says that no check comes. Where no workflow runs for the pull request, and with `--allow-no-checks` unless `--grace` is given, `wait` and `merge` do not wait for a first check; one that shows up is still waited for. A draft whose checks were all skipped is pending where a workflow runs on pull requests: a check is still to come, and `merge` marks the draft ready and waits for it. A head commit whose message holds `[skip ci]`, `[ci skip]`, `[no ci]`, `[skip actions]` or `[actions skip]`, or ends in a `skip-checks: true` trailer, gets no workflow run from GitHub, also not when the pull request is reopened: where a workflow runs for the branch and no check is on that commit, the gate fails and names the tag, `wait` and `merge` say so at once instead of waiting for a first check, and the way on is to push a commit without the tag or trailer. GitHub honours these only for push and pull request runs: where a `pull_request_target` workflow runs into the base, the gate waits as usual |

Merging names the tested commit (`--match-head-commit`), so a commit pushed meanwhile is not merged. The helper has no `--admin` option, and `gh pr merge --admin` is refused like every other form of it. In the Bash tool, Claude merges only with `ship.py merge`: `bash-guard.py` refuses `gh pr merge` in any form and the merge API reached through `gh api`, curl or wget ([what it refuses](hooks.html#merges-and-github-writes)). A merge through a GitHub MCP server's own tool is not checked yet ([#591](https://github.com/bruce188-labs/pipelinekit/issues/591)). The helper's own merge call runs inside the helper, where the hook does not see it. A project using the kit that merges with `gh pr merge` in its own instructions or scripts switches to `ship.py merge`. The merge method follows the base branch: a merge commit where it already has them, else squash.

Marking a draft ready, which a merge needs, can start checks, add reviewers or turn on branch protection, so the helper then merges only if the pull request stayed mergeable for the whole settle time (`--settle S`): 30 seconds or, while a check is still to come because none has run or a workflow starts on `ready_for_review`, the `--grace` time when that is longer (90 seconds by default; `--grace 5` leaves it at 30). While it watches it reads the head, the checks, the reviews and whether GitHub can merge; the author, the title and the base were checked before the draft was marked ready and are not checked again. Where a workflow runs on pull requests, a check must have really run by then, not been skipped on the draft, unless `--allow-no-checks` is given. Otherwise it stays ready and unmerged. The last output line is the outcome: `Merged #12 into main ...`, `Not merged: ...` or `STOP: ...`. Two runs end otherwise: `merge --dry-run` with every gate holding ends with `Dry run. Would ...`, and a usage error ends with an `error:` line of argparse and exit code 2 (`ship.py merge: error: ...` for a bad value, `ship.py: error: ...` for an unknown option). The gate table goes to stdout and the waiting lines to stderr, in the order they happen, also through a pipe.

A stack of pull requests merges bottom-up. After each merge, the helper moves your own open pull requests based on the merged branch to the branch it merged into (`gh pr edit --base`) and merges that branch into each of them (`gh pr update-branch`). One line names each pull request moved, and each it left alone: someone else's, or one where a command failed, with what to do by hand. Where the repository deletes head branches after a merge, GitHub may move those pull requests itself before the helper looks; then none is named or updated, and their `up-to-date` gate says what to merge. The `stack` gate reads the loop records in `docs/loops/` of every worktree, a local file like the test record.

## The release gate

The release gate leans towards asking. A feature branch into `release/v1.0` merges as an ordinary change; the release branch into `main` does not. A title counts when made of release words (`chore: prepare 0.3.0`, `Bump version: 1.2.3 to 1.2.4`, `chore: release kit 1.2.0`, `chore: bump version in package.json`, `chore: weekly release`, `chore: patch`, `Deploy`), not when about a release (`fix: release 1.2.0 broke the installer`, `chore: release script`), a dependency (`chore(deps): bump lodash to 4.17.21`) or a tool (`ci: bump python version to 3.12`); `docs`, `test`, `style`, `refactor` and `perf` titles never count.

The gate also reads the diff against the base branch, without a list of known manifests: a version is ordinary where versions of other things are known to live, and held elsewhere, in any file format.

Held are:

- any change to a version file (`VERSION`, `version.txt`, `.bumpversion.cfg`, `.release-please-manifest.json`) and any numbered file in a release-notes directory (`docs/releases/1.2.4.md`, `docs/whatsnew/1.2.4.rst`, and the same under `changes/`, `news/` or `history/`);
- a new or changed value under a key with `version` in its name, in any manifest or data file: `package.json`, `pyproject.toml`, `Cargo.toml`, `pom.xml`, a `.csproj` or `.nuspec`, `Chart.yaml`, `Info.plist`, `CMakeLists.txt`, `build.gradle`, `setup.py`, `AssemblyInfo.cs`, `version.h`, an Ant `<property name="version" value="1.2.4"/>`, a `.nix` file, and unknown ones. In a file of no known format, a line that only swaps one three-part number for another counts too;
- a line of source code that sets a quoted version: an assignment (`__version__ = "1.2.4"`, `public static readonly string Version = "1.2.4";`), a key of an object, a struct or a dictionary (`version: "1.2.4",`), a `#define APP_VERSION "1.2.4"`, a tuple (`VERSION = (1, 2, 4)`, `__version_info__ = (1, 2, 4)`), Sphinx's `release = "1.2.4"`; and the header comment of a WordPress plugin or theme or of a userscript (` * Version: 1.2.4`, `// @version 1.2.4`). `app.config.*` and `vite.config.*` are read as manifests, so a Vite `define` with `JSON.stringify("1.2.4")` counts;
- a new version heading in release notes (`CHANGELOG`, `CHANGES`, `HISTORY`, `NEWS`, `RELEASES`, `RELEASE_NOTES`, with any extension): `## 1.2.4`, `## [1.2.4] - 2026-11-10`, `1.2.4` over an underline, `**1.2.4**`, `## kit 1.2.4`, a link definition `[1.2.4]: ...`, the first line of a `debian/changelog` entry (`demo (1.2.4-1) unstable; urgency=medium`).

Ordinary are: lock files; files that pin tools (`.nvmrc`, `.python-version`, `Dockerfile`, `docker-compose.yml`, `requirements*.txt`, `.pre-commit-config.yaml`, `packages.config`, `deps.edn`); everything under `.github/`, `.circleci/` and `.devcontainer/`; files in test, fixture, example and vendor directories; documentation (`README`, `.md`, `.rst`, `.txt`, `.html`); dependency tables and elements (`dependencies`, `[dependencies.clap]`, `<parent>`, `<dependency>`, `engines`); keys that name a tool or a format from a fixed list (`python-version`, `apiVersion`, `schemaVersion`, `minSdkVersion`); a whole number under a plain `version` key (`version: 2` is a format version); a changelog entry under an existing heading.

No diff reading is complete, so three more things decide:

- `ship.py record --result pass` needs `--release yes` or `--release no`: whoever ran the test knows what the change is, and `yes` holds the pull request until a new commit, also when a later round on the same commit says `no`.
- A project names its own release files and branches on lines of their own in its `CLAUDE.md`: `Release files: app/build.txt, deploy/` and `Release branches: team-*, customer-*`. A change to such a file, and a pull request from or into such a branch, is held. A file value reads the way `.gitignore` reads a pattern: `deploy/`, and a plain name such as `deploy`, cover everything below a directory of that name at any depth, while `/deploy/` and `infra/deploy` cover only the one at that path; a glob such as `*.ver` without a slash matches the file name at any depth. In a glob `*` stays within one directory and `**` spans any number of them: `deploy/*.yml` covers `deploy/app.yml` but not `deploy/eu/app.yml`, which `deploy/**/*.yml` covers. Like a plain name, a glob covers everything below a directory it matches: `deploy/*` covers `deploy/eu/app.yml`. A value may end a sentence: `deploy/.` is `deploy/`. The `release` gate names a value that matches no tracked file under its line in `status`. A branch value ending in `/` covers every branch that starts with it; anything else is a glob on the whole name. As with the opt-out line, the base branch's `CLAUDE.md` counts too.
- A branch other pull requests were merged into is a stage, whatever its name, and merging it on is a promotion. The helper asks GitHub about every head branch but topic branches (`feat/...`, `fix/...`); without an answer nothing merges.

The gate guards against a slip, not one written to get past it. It misses: a version in a place the lists call ordinary (a label in a `Dockerfile`, a file under `tests/` or `examples/`, a `.md` file that is not release notes, a whole number under a plain `version` key); a version that source code builds at run time (`VERSION = ".".join(parts)`); a version in a `.tf`, `.tfvars` or `.hcl` file, where Terraform pins its providers and modules; a version Maven takes from `<properties>` or `${revision}`; files over 1 MB and binary files; a release whose title uses no release word (`chore: go live`) and whose diff sets no version. It holds some non-releases: a nested package getting its first version, a version-like setting in a config file, an Ant property that pins a dependency (`junit.version`), a key that names a tool outside the fixed list (`KUBECTL_VERSION` or `POSTGRES_VERSION` in a `Makefile`, `postgres_version:` in Ansible vars), and the branch names and titles below. The tool list stays fixed on purpose: a project can carry the name of a tool, and a wider rule would let its own version through. When it holds one of these, check the change and merge the pull request yourself.

How the gate reads some common branch names and titles:

| Branch the pull request comes from | Outcome |
|---|---|
| `qa-fixes`, `staging-eu`, `nightly-build`, `canary` | held: `qa`, `staging`, `nightly` or `canary`, alone or with one more part |
| `qa-fixes-login`, `staging-eu-2`, `dev-tools`, `test-utils`, `beta-feature` | ordinary: more than one part after the stage word, or a word that only names a stage when it stands alone |
| `feat/qa-fixes`, `hotfix/login`, `feat/21-v2`, `update-deps` | ordinary: a topic branch, or no stage or version word |
| `hotfix/1.2.1`, `prepare-1.2.0`, `bump-version`, `chore/bump-version`, `v2`, `1.x` | held: a version in the name, or a version bump |
| `release-notes-script`, `docs/release-notes` | ordinary: about release notes, not a release |

| Title | Outcome |
|---|---|
| `chore: lodash 4.17.21`, `chore: kit 1.2.0`, `chore: 1.2.0`, `chore: v2` | held: a name and a number, or a number alone |
| `chore: bump lodash to 4.17.21`, `chore(deps): bump lodash to 4.17.21`, `chore: upgrade react to 18.2.0` | ordinary: a dependency moves to a version |
| `chore: node 20`, `chore: python 3.12`, `fix: crash in 1.2.3` | ordinary: a tool, or a sentence about another version |
| `chore: release`, `chore: weekly release`, `chore: patch`, `chore: update version`, `Deploy` | held: a release word on its own |
| `chore: release script`, `docs: release 1.2.0`, `deploy docs`, `fix: patch`, `feat: v2 api` | ordinary: about how releases are made, a quiet or plain type, or more than the release word |
| `chore: go live` | ordinary, although it may be one: no release word and, unless the diff sets one, no version; say `--release yes` |

Known working branches: the default branch; the shared branches `develop`, `development`, `dev`, `integration`, `staging`, `stage`, `next`, `beta`, `alpha`, `canary`, `preview`, `nightly`, `edge`, `uat`, `qa`, `preprod`, `test`, `testing` and `trunk`; branches under `integration/`, `staging/`, `stage/`, `uat/`, `qa/` and `preprod/`; release lines: anything starting with `release/`, `release-`, `releases/`, `rel/`, `rc/`, `hotfix/`, `support/` or `maint/`, and bare versions such as `1.x` or `v2`; topic branches such as `feat/12-base` (a stacked pull request). A pull request into any other branch (`customer-a`, `release`) is held: the helper cannot know what it is; name a release branch on a `Release branches:` line. As a head branch, `hotfix/login-crash` is an ordinary fix; only a versioned hotfix branch (`hotfix/1.2.1`), or one other pull requests were merged into, is held.

## Updating a stack

A stack is pull requests built on each other: `feat/b` targets `feat/a`, which targets `main`. To bring every branch up to date, bottom-up:

```bash
python3 ~/.claude/skills/ship/ship_stack.py update feat/b          # merge, print the push commands
python3 ~/.claude/skills/ship/ship_stack.py update feat/b --push   # merge and push, never forced
```

The command reads the order from the bases of the open pull requests in the remote's GitHub repository, not from a list typed by hand, and merges each base into the branch built on it. The walk down ends at a branch without an open pull request, at the default branch, or at another long-lived branch such as `develop`, `staging` or `release/2.0`; those are never updated, so a release pull request is left alone. A branch with more than one open pull request is refused, since the order is then not clear. The bottom is merged from its remote-tracking branch, so commits only in your local copy of it stay out. Before each merge the command reads the pull request again, and it refuses the wrong direction: a base that already holds its head. Pushed, such a base makes GitHub close the pull request as merged. A branch behind or diverged from its remote branch, checked out in a worktree with uncommitted changes, or in the middle of a rebase, is refused before anything changes. The first conflict stops the run: the merge is aborted, and the output names the branch, its base, the branches left and the command to run again once you have resolved it by hand. Branches already up to date are left alone, so the second run goes on where the first stopped.

`--remote NAME` reads another remote (default `origin`). `--push` pushes to `origin` only, the rule `bash-guard` has for a typed push; with another remote it is refused before anything changes, and the run without `--push` prints the push commands. The exit code is 0 when done, 1 when stopped or refused, 2 when it could not run.

Only branches whose new commits are merges and commits from their base are pushed or listed: a branch with commits of its own is named and left, with the branches above it, for you to test and push. `--push` checks every branch it is about to push against the open pull requests into it before the first push, and pushes nothing when one of them would be closed as merged.

The `pre-push` hook guards the same mistake for any push: it refuses one whose new tip holds the head commit of an open pull request into the pushed branch, and names the pull request (see [Rule ids](hooks.html#rule-ids-and-the-event-log)). Without `gh`, when GitHub does not answer within a few seconds, or when the remote is an ssh host alias that `ssh -G` does not resolve to GitHub, it lets the push through and says the check was skipped. `ALLOW_PR_MERGE_PUSH=1` lets such a push through on purpose.

## What stays yours

Release pull requests, tags, publishing, production deploys, others' pull requests and anything behind a required review or branch protection stay yours. Claude also stops and asks when the same finding is still open on three tested commits in a row (the first try and two fix attempts; more rounds on one commit count once, so recording the same failure again does not stop), after five failed rounds in a row, when the judge loop waits for you, or a test needs a decision the criteria leave open. A stuck loop shows in `ship.py status` and blocks `ship.py merge` until you decide. A stopped test, `ship.py park` and a judge loop that waits for you also hand the stop over: your own pull request gets the `needs-owner` label, and an issue assigned to you names the stuck findings (a second stop comments on the open one), and `ship.py status` in a new session lists your pull requests that wait, each with its owner issue (`status --json` adds `waiting_error` when the list cannot be read). While the label is on, or the owner issue is open, the `review` gate stops `status` and `merge`, also for a stop made before the pull request opened or one whose label could not be set; a stop again on the same work adds to the one owner issue, also one opened for the branch before the pull request, and a retry that says the same adds nothing. For someone else's pull request, one from a fork, or, before there is a pull request, a repository you cannot write to, nothing is filed: the helper says so and you tell the user. Once you decide, take the label off, close the issue and go on; Claude asks you instead of closing it. The other stops (`policy`, `release`, `own`, `review`) only exit 3.

`Merges: ask first` in a project's `CLAUDE.md` turns self-merging off there, in `~/.claude/CLAUDE.md` everywhere, as does `PIPELINEKIT_MERGE` set to anything non-empty but `auto`; Claude then asks first. The line counts alone on a line, as a list or task item, a heading, a table cell or two cells of a row (`| Merges | ask first |`), in bold, as a block quote, in quotation marks (`"Merges: ask first"`), in backticks or in an HTML comment; so do `Merging: ask first`, `Merges - ask first`, `Merges: always ask first`, `Merges: never`, `Merges: off` and `Merges: manual`. A sentence that starts with the line counts too (`Merges: ask first is what we want.`): when in doubt, the helper asks. A sentence that only mentions it further on does not. The base branch's `CLAUDE.md` counts too, so a branch cannot drop the line for its own pull request.

## Test reports

Test reports and screenshots go to the project's `docs/uat/`, which stays local: `ship.py prepare` adds it to `.git/info/exclude` before the test starts, so `git status` does not list the reports (`ship.py record` adds it too), and it is on the never-stage list. `ship.py status` and `ship.py merge --dry-run` change nothing in the repository. `/kit` reports whether `gh` and Playwright (not installed by the kit) are available.

```bash
python3 ~/.claude/skills/ship/ship.py status           # every gate, with the reason
python3 ~/.claude/skills/ship/ship.py prepare          # keep docs/uat/ out of git, print the report paths
python3 ~/.claude/skills/ship/ship.py park --reason '...' --open F2   # stop for you: label needs-owner, open an issue
python3 ~/.claude/skills/ship/ship.py merge --dry-run  # what would be merged, and how
```

Exit code 0 means done, 1 a failed gate or check, 2 that the helper could not run, 3 stop and ask.
