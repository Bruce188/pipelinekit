---
diataxis: how-to
---

# Move a repository to Claude Projects

A cloud session, a scheduled task in the cloud and a thread of a Claude project start without the `~/.claude` of your computer, so without the kit. One setup script puts the kit there, and one text gives a project the same rules. This page has both, and says what was seen to work and what was not tried.

<!-- richness-exempt: a how-to with one script and three tables -->

Moving is your choice. A project with `Cloud: off` on a line of its own in its `CLAUDE.md` stays on your computer and works there as before: nothing on this page applies to it, and the kit never advises you to move it.

## Set up the environment

A [cloud environment](https://code.claude.com/docs/en/cloud-environments) has a field **Setup script**. Its script runs before Claude starts. Put this in:

<!-- setup-script -->

```bash
PIPELINEKIT_REF=main # the version: a branch, a tag or a full commit id
( file=$(mktemp) && trap 'rm -f -- "$file"' EXIT && curl -fsL --max-time 10 "https://raw.githubusercontent.com/Bruce188/pipelinekit/$PIPELINEKIT_REF/scripts/cloud/setup.sh" -o "$file" &&
  bash "$file" "$PIPELINEKIT_REF" ) ||
  echo 'pipelinekit setup: step "download the setup script" failed: check the temporary folder and network. The session still starts. Run /kit to check any existing install.'
```

It gets the kit into `~/.local/share/pipelinekit` and runs its installer without serena and with the global git hooks. It asks nothing, needs no login and handles no secret. Do not put one into the field either: everyone who can use the environment can read it.

Each run replaces installed kit files such as skills and git hooks in `~/.claude` **without a backup**. Save your edits elsewhere before running setup again. If setup finds local commits, edits or conflicting ignored files in `~/.local/share/pipelinekit`, save your work and move that folder aside before retrying.

If a download or checkout stops halfway, run setup again. It can replace an empty, unfinished clone or retry an interrupted update once Git is idle. Leave the Git lock in place so setup can check the interrupted checkout. If setup reports a full disk, free space before retrying. The log may be empty in that case.

**The version.** You choose it in the first line, and the script prints it with its commit. It must be a version that has `scripts/cloud/setup.sh`; an older one stops at the download.

| You write | You get |
|-----------|---------|
| `main` | The newest release. A new one comes in when the environment is built again |
| A tag | That release, until you change the line |
| A full commit id (40 characters) | Exactly these files, always. Take this when nobody else may change what runs in your sessions |

The script runs as root and so does the kit's installer, so name only a version you trust.

**When it runs.** The first session of an environment runs it, and later ones start from a saved copy of the disk. By Anthropic's page it runs again when you change the script or the allowed hosts, and after about two days. On 2026-12-29 a run on an empty home folder in a cloud container took 4 seconds and a second run 3. A script over about five minutes would not be saved; the setup field gives curl 10 seconds, then the script gives Git 120 seconds for the download and the installer 150 seconds.

**When a step fails** the script prints one line and ends with exit code 0, so the session starts anyway:

```text
pipelinekit setup: step "get the kit" failed: <reason>. The session still starts. Run /kit to check any existing install. Log: ~/.local/state/pipelinekit/cloud-setup.log
```

Because setup exits successfully, the environment can save a failed install and reuse it for about two days. Run `/kit` to see which parts loaded. If the command is missing, read `~/.local/state/pipelinekit/cloud-setup.log`. After fixing the cause, change the environment's setup script (even adding a comment line works) and start a new session to run it again.

**Your name.** The kit's `CLAUDE.md` names you. The script runs before the environment's variables are set, so to give a name add `export USER_NAME="Your Name"` above the `curl` line. Without it the name comes from git, or is the login name of the machine.

**The network.** The script needs `raw.githubusercontent.com` and `github.com`. Both are on the default list of allowed hosts; an environment without network access cannot get the kit.

Start a new session and type `/kit`. In a cloud session its report says which parts are active and, for each one that is not, what holds the rule instead: the git hooks, CI or branch protection. [Self-check](self-check.html#in-a-cloud-session) explains the lines.

## Move a repository to a project

You do these steps; the kit changes none of these settings.

1. **Check that it can move.** The repository is on github.com, your account can push to it, and the Claude GitHub App is installed on it. Everything the work needs is pushed. Nothing it needs is on the list of [what stays](#what-stays-on-your-computer).
2. **Protect the base branch on GitHub.** Turn on a rule that asks for a pull request and for green CI. It is the only guard that holds whatever a thread loads.
3. **Put the repository's own rules in its `CLAUDE.md`**: how to build and test it, and lines such as `Merges: ask first`. Every thread reads that file.
4. **Set up the environment** as above.
5. **Create the project** at [claude.ai/code/projects/browse](https://claude.ai/code/projects/browse), and add the repository under **Context**.
6. **Choose the environment** in **Project settings > Environment**.
7. **Fill in the project's instructions.** The text is in `~/.claude/skills/kit/project-instructions.md`; ask Claude to fill it in for your repository, or do it by hand. Paste it into **Project settings > General > Project instructions**, which holds at most 16,000 characters.
8. **Try one small issue.** Ask the thread to run `/kit` first. If `/kit` is not there, the project's instructions, CI and the branch rule are what holds.

New settings reach new threads, not threads that already run.

## What moves along

| Part | In a thread of a project | What to do |
|------|--------------------------|------------|
| The code, its history and its branches | Yes, what is pushed | Push first |
| `CLAUDE.md` and `.claude/rules/` of the repository | Yes | Nothing |
| `.claude/skills/` of the repository | Both the [Projects](https://code.claude.com/docs/en/claude-projects) and [Claude Code on the web](https://code.claude.com/docs/en/claude-code-on-the-web) pages say repository skills load, with exceptions (2026-12-29) | Check in one trial thread |
| `.claude/settings.json` of the repository: hooks, permission rules, `env` | No | Git hooks, CI and branch protection instead; variables go in the environment |
| `.mcp.json` of the repository | No | Connectors of your Claude account |
| `~/.claude` of your computer, with the kit | No | The [setup script](#set-up-the-environment) |
| Issues and pull requests | Yes, through the GitHub App | Nothing |
| Local notes in `docs/`, ignored files, stashes, unpushed work | No | Finish or push it, or keep it local |

Source: Anthropic's pages on [Projects](https://code.claude.com/docs/en/claude-projects) and [cloud environments](https://code.claude.com/docs/en/cloud-environments), read on 2026-12-29.

## What stays on your computer

- **Secrets**: `.env` files, keys, and work that cannot be done without them.
- **Live services**: a local database, a service behind a VPN, production access, a phone or another device.
- **Work without a remote**, or on a host other than github.com.
- **Code that handles money or credentials**, unless you decide otherwise for that repository.

Keep a whole repository local with `Cloud: off` in its `CLAUDE.md`. A project can also run a single thread on your computer through Remote Control; that thread uses your own `~/.claude`, so the whole kit.

## What loads in a cloud session

What a setup script writes to `~/.claude` is only useful when the session reads it. Anthropic's page says so for `CLAUDE.md` and does not say it for the rest, so it was tried, with Claude Code 2.1.358:

| Part | `claude` started in a cloud container, with the home folder the script had filled | A cloud session whose environment ran the script | A thread of a project |
|------|------|------|------|
| `CLAUDE.md` | Loaded, 2026-12-29 | Not tried | Not tried |
| Skills | Loaded, 2026-12-29: eight of the ten at the start, `docs-writer` once a file in `docs-source/` was read | Not tried with the kit; on 2026-12-29 a session listed a skill that the platform itself had put into `~/.claude/skills` | Not tried |
| Agents | Loaded, 2026-12-29: all five | Not tried | Not tried |
| Settings hooks | Ran, 2026-12-29: the session-start hook, and `bash-guard.py` refused a push to `main` | Not tried | Not tried |
| Permission rules | Held, 2026-12-29: reading a `.env` file was refused | Not tried | Not tried |
| Git hooks | Ran, 2026-12-29: a bad commit message and a push to `main` were refused | Not tried | Not tried |

`docs-writer` and `dotnet-conventions` are bound to paths, so a session lists them only once it works on such a file. For `dotnet-conventions` that was not tried.

Do not build on a "not tried": run `/kit` in the session. It counts a part as active only when it sees a sign of it there.

## Codex from the cloud

- **Reviews** run in Codex's own cloud: write `@codex review` as a comment on the pull request. Codex reads the section `## Code Review Rules` of the repository's `AGENTS.md`. This needs Codex connected to the repository, which you do once in Codex's settings ([Codex on GitHub](https://learn.chatgpt.com/docs/third-party/github)).
- **Builds with Codex** stay on your computer, where you are logged in to it.
- **Never copy Codex's login file** into a cloud session, an environment, a setup script or a repository. It is a secret, and whoever has it is you.
