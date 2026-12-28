---
diataxis: how-to
---

# Review in the cloud

A cloud session of Claude Code can take a change all the way to "ready to merge": build it, run the judge loop, test it. Your computer then checks the records and merges. Without a cloud session nothing on this page is needed, and everything works as before.

<!-- richness-exempt: a short how-to with commands and one table -->

## Install the kit in a cloud session

A cloud session starts without your `~/.claude`. In its checkout, before anything is judged:

```bash
git clone https://github.com/Bruce188/pipelinekit ~/pipelinekit   # add --branch NAME for another version
bash ~/pipelinekit/scripts/install.sh --no-serena --git-hooks
python3 ~/.claude/skills/kit/check.py --cloud
```

The last command is the check. Besides the usual [self-check](self-check.html) it tests that the checkout has a remote and its whole history (a shallow clone cannot be compared with its base), that `gh api` answers about the repository with write access, and that `ship.py` and `loop.py` start. It exits 1 and names what to do when one of these is missing.

Agents and skills load when a session starts. In a session that installed the kit itself, start the judge loop with `--agents fallback` and read the skills' `SKILL.md` files by path. To have them from the start, put the first two commands into the setup script of the cloud environment.

`gh pr` and `gh issue` need GitHub's GraphQL API, which cloud sessions are refused. The helpers notice that and read the same facts with `gh api`. Labels, comments, marking a pull request ready and merging stay with your computer: `ship.py merge` refuses in such a session. `ship.py status` works there; its `linked` gate fails, because the issues GitHub links to a pull request can be read over GraphQL only.

## Send the records and merge

In the cloud session, with the judge loop ended and the test recorded on the pushed commit:

```bash
python3 ~/.claude/skills/ship/ship.py export
```

On your computer, with the branch checked out:

```bash
git pull
python3 ~/.claude/skills/ship/ship.py import
python3 ~/.claude/skills/judge-loop/loop.py status   # the same rounds, scores, models and tokens
python3 ~/.claude/skills/ship/ship.py merge
```

The records travel as one commit on a ref of their own, `refs/pipelinekit/records/<branch>-<hash>`, on the same remote. A normal clone or fetch does not bring it, no branch holds it, and it has no history in common with the project, so no pull request can. Where a remote takes branches only, `ship.py export --as-branch` uses a branch named `claude/pipelinekit-records-<branch>-<hash>` with the same commit. After the merge the ref can be deleted with `git push origin --delete <ref>`.

A record on your computer that an import replaces is moved aside, to `docs/loops/<name>/build.1` or `docs/uat/<name>.json.1`. Failed test rounds of your computer stay in the joined record, so the stop after repeated failures still counts them.

## What is refused

`import` checks everything before it changes a file. Each refusal ends in `Not imported: <reason>. Nothing was changed.`

| Record | Why it is refused |
|--------|-------------------|
| Of another repository | GitHub's own number of the repository differs; a renamed repository keeps its number |
| Of another branch, or with one part of another branch | The branch it names is not the one checked out |
| For another commit | The commit is not the checked-out one. An earlier one counts only when nothing but clean merges of the pull request's base came after it: a merge that was resolved by hand, or that holds another branch, does not count |
| Against another base | The base of the pull request decides, never the record |
| Changed, or cut short | A file's size or SHA-256 is not the one the manifest names |
| Half an export | A file is missing, or one is there that the manifest does not name |
| Not a finished record | A loop still running, a missing round, `done` without a 10 from each judge, a pass with open findings |
| From an account without write access | GitHub says the account it names cannot write; also when GitHub does not answer |
| Older than what is there | Your computer's record has rounds the other lacks, or a later import is there already |

After the import the [merge gates](shipping.html#the-merge-gates) read the record by the same rules as a local one, and the reason they print says who sent it.

## What a record proves

An imported record proves as much as a local one: for this commit, the judge loop saved these results and the test was recorded as passed. It does not prove that a judge ran, or judged well.

- **Certain:** an account with write access put it on the remote. Nobody else can: a pull request from a fork reaches only `refs/pull/`, which the import never reads.
- **The record's own word:** which of the accounts with write access it was. GitHub keeps who pushed for branches only, so `--as-branch` is checked against that and the separate ref is not.
- **Not covered:** an account with write access can write a record by hand, as a session on your computer can edit a local one.

## What stays private

Before a record leaves, home folders, temporary and mounted folders, e-mail addresses, tokens and the login and host name of the machine are replaced by short marks, and the export stops if one is left. The judges' answers, the diffs and the tester's report are not sent, so more rounds of an imported loop run in the session that made it; your computer can accept it, settle its items and file them. The items of the loop are, with the judges' own words about the change: on a public repository those are public.

## The full test run

Where the project has CI, the full suite is the CI run on the exact commit. `ship.py merge` prints a `Full test run:` line: the runs it read, or that CI has none and the tests run on your computer as before. `ship.py combined` merges the stack as always, but does not run the `Checks:` commands when CI passed on a commit that holds exactly the merged files, with the release branch's own workflow. That is the case for a stack in one line that is up to date; two branches side by side were never tested together, so their checks still run. `combined` can also run in a cloud session: its passed record travels with the export of the branch it ran on.
