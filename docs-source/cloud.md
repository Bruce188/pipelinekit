---
diataxis: how-to
---

# Review in the cloud

A cloud session of Claude Code can take a change all the way: build it, run the judge loop, test it and merge it. Or it stops before the merge, and your computer checks the records and merges. Without a cloud session nothing on this page is needed, and everything works as before.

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

`gh pr` and `gh issue` need GitHub's GraphQL API, which cloud sessions are refused. The helpers notice that and use `gh api` for the same facts and the same changes. Where `gh pr` works, nothing changes.

## Merge in the cloud session

With the judge loop ended and the test recorded on the pushed commit:

```bash
python3 ~/.claude/skills/ship/ship.py merge
```

It checks [every gate](shipping.html#the-merge-gates) it checks on your computer, and a fact it cannot read stops the merge. Then it merges through GitHub's REST API and names the commit that was checked, so GitHub refuses the merge when a newer commit was pushed meanwhile.

**Two sessions, one base.** The base is read once more right before the merge. When it moved since the gates were read, every gate is checked again; mostly the branch is then behind, and the merge stops until the base is merged in and the test ran again. GitHub's REST API cannot tie a merge to a commit of the base, so a gap of about a second is left between that read and the merge. The helper reads afterwards what the merge was made on. When something came in between, the last line says that the two were not tested together, and the exit code is 1: the merge stands, so read CI on the base before anything else merges. Only GitHub can close the gap: with the branch rule "Require branches to be up to date before merging" it refuses the second merge.

**A session that may not merge** ends on one line, `Not merged: this session may not merge #N: <reason>`, and changes nothing else: no label, no comment, no switch of branch. If GitHub refuses permission to take the lock or merge, the helper restores a draft it marked ready and reports if that failed. [Send the records](#send-the-records-and-merge) and merge on a machine that may.

**What stays with you** is the same as on your computer: releases, `Release files:` and `Release branches:`, `Merges: ask first`, required reviews, protected branches and pull requests somebody else opened. Three things are stricter here:

- GitHub lets an administrator's merge through its REST API past a rule of the branch, without a word. So the helper reads the rules and the protection of the base itself, and stops at one that is not met or that it cannot check (signed commits, code owners, resolved conversations, a merge queue).
- A cloud session often may not read the protection of a branch. The base then counts as one that requires a review, and you merge.
- An issue linked by hand in the sidebar of a pull request stops the merge: the REST API does not say which issue it is. Name it in the body instead.

One thing the cloud cannot see: a `Merges: ask first` that is only in the `~/.claude/CLAUDE.md` or `CLAUDE.local.md` on your computer. Put the line in the project's `CLAUDE.md`, or set `PIPELINEKIT_MERGE=ask` in the variables of the cloud environment.

In cloud mode the final CI check accepts an empty result when no workflow applies or you passed `--allow-no-checks`. A missing required check, a check that disappeared, or an incomplete GitHub response still stops the merge.

## Merge locks

Cloud sessions take turns merging into each base branch. The remote ref
`refs/ship-locks/<base>` records the phase and pull request number in its
latest commit. Percent-encode the base as one component. For example,
`release/x` uses `refs/ship-locks/release%2Fx`. **Never delete a lock by hand during a merge.** An old ref
can be normal. Check its latest commit message.

- `idle` stays in place so a delayed session cannot reuse an earlier lock.
- `checking` expires after 600 seconds. Wait for the remaining time shown by
  the helper and run `ship.py merge` again. It can take over an expired check.
- `merging` records the tested head. If GitHub confirms the pull request
  merged into this base and its merge commit is on the base, another session
  can take over immediately. This also covers a newer head merged elsewhere
  into the same base.
- If the pull request is open, closed without merging, or moved to another
  base (even if merged there), wait until the `merging` lock is 600 seconds
  old. Run `ship.py merge` again after the wait shown by the helper.

An unreadable, missing or inconsistent answer keeps the lock in place.
Ask a maintainer to check access to the pull request and verify the base
history. If the pull request is permanently unavailable, stop all merging
sessions, wait for outstanding requests to finish and confirm the lock has
expired. A maintainer can then advance the unchanged lock tip by fast-forward
to a child commit with the same tree and message
`ship idle <PR number> <Unix seconds> <32 fresh lowercase hex digits>`.
If the tip changes, stop and inspect the new owner.

## Send the records and merge

To merge on your computer instead: in the cloud session, with the judge loop ended and the test recorded on the pushed commit:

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

The export stores one SHA-256 digest of the entire ordered acceptance checklist before hiding private text. After import the tested gate compares that digest with the current issue criteria. If any text changed or an older import has no digest, repeat the acceptance test and record its result.

The export does not send a line that holds a coded character, whatever the line says. It writes `[withheld]` in its place, or up to three asterisks for a line of fewer than ten characters. A coded character is one of these:

- A backslash code with digits or braces: `\x69`, `\u0069` (also with more than one `u`), `\u{69}`, `\N{...}`, `\o{151}`, octal `\151` or CSS `\69`. The PowerShell form, a backtick with `u{69}`, counts too.
- A CSS code that starts with a letter, such as `\eb` or `\ff0d`, when it stands for a character that names, hosts or paths are made of: a Latin letter, a digit, a hyphen, an invisible character or one of `. _ @ / \`. It stays when it is only the start of hidden text, such as `\b` before a login.
- A percent code: `%69` or `%u0069`.
- An HTML entity, by number or by name, with or without its semicolon: `&#105;`, `&#x69;`, `&period;` or `&lt`.
- Characters that together are the bytes of one UTF-8 character, such as `Ã«`.

When the export recognizes a split code, it omits and counts every line of it, including blank lines. Ordinary text can be left out this way too: when a paragraph ends in `%` or a backslash and the next one starts like the rest of a code, as in `100%`, a blank line and `added later`, the last line of the first and the first line of the next are both left out. A line between them that holds only your login does not prevent that. The same happens when a paragraph ends in `&` and the next one starts like the name of an HTML entity, such as `lt` or `copy it`. The blank lines count as well: `%`, a blank line and `2e` count as three withheld lines.

The later lines can start with marks of a diff, a quote, a comment, a list or a table, such as `+`, `-`, `>`, `#`, `//`, `"`, `*`, `|` or `1.`, several in a row too. Split codes and logins with spaces are also checked after `;`, `%`, `...`, `PS C:\>` or `12:` followed by a space. Terminal colours, invisible characters and the line separator U+2028 inside a code do not hide it.

Some split percent codes stay behind a prefix. A line ending in `%` followed by `; 2e` forms a dot and both lines are withheld. With `; 2b` instead, the code would be `%2b` (a plus sign) and both lines stay. The same applies to `%`, `...` or `PS C:\>` followed by a space. In `12: 2b` the number itself completes `%12`, so both lines are withheld.

A normal Windows path stays, although `\de` in `C:\dev\app` could be a CSS code: a path from a drive letter or a network share, or a relative one with several parts. Only its private part is hidden. The line is still left out when the path, with its separators read as codes, gives a name, login, home folder, address or token that has to be hidden, such as `C:\work\jan\2ekwist` for the login `jan.kwist`. It is also left out when the path has only numbers for names, such as `C:\2024\1`, and for numbers in a relative path.

For each file the export prints how many lines it left out, why, and where they are. A coded character in the name of a JSON field stops the export, which then names the place. Short escapes such as `\n` and `\t`, and regex classes such as `\d`, stay.

In all other lines the export hides home folders, dashed project folders, local logins and machine names. It also hides temporary and mounted folders, e-mail addresses (with letters of any script) and tokens. A name with a space in it is also found when it goes on in the next line behind such marks, even if one of the two lines is left out, and a home folder right behind the `+` or `-` of a diff. The name of the remote in the loop's base ref becomes `origin` and the name of its plan loop becomes `plan` when they hold private text. A final scan stops the export and names the file and field if private text remains.

The rule does not find private text in base64, hex dumps, lists of character codes, quoted-printable text (`=69`), `U+0069` notation or look-alike letters. Do not put such text in a record.

Ordinary text and clear API routes such as `GET "/home/a/b"`, `/api/home/x/y` and `/v1/Users/42/home` stay unchanged. When a route could also be a home folder, privacy comes first. For example, the export hides the home prefix in a bare `/home/quux/report` and hides a known local login even inside a route.

The judges' answers, the diffs and the tester's report are not sent, so more rounds of an imported loop run in the session that made it; your computer can accept it, settle its items and file them. The items of the loop are, with the judges' own words about the change: on a public repository those are public.

## The full test run

Where the project has CI, the full suite is the CI run on the exact commit. `ship.py merge` prints a `Full test run:` line: the runs it read, or that CI has none and the tests run on your computer as before. `ship.py combined` merges the stack as always, but does not run the `Checks:` commands when CI passed on a commit that holds exactly the merged files, with the release branch's own workflow. That is the case for a stack in one line that is up to date; two branches side by side were never tested together, so their checks still run. `combined` can also run in a cloud session: its passed record travels with the export of the branch it ran on.
