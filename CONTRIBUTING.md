# Contributing to pipelinekit

Thanks for your interest in pipelinekit.

## Workflow

Branch from `main`, keep changes small, open a PR. CI runs on every pull request, whatever branch it goes into, so a pull request stacked on another one gets its checks too. Before pushing, run the commands of the `lint` job in `.github/workflows/ci.yml` as it runs them (shellcheck and ruff). Run `bash tests/test_install.sh`, `bash tests/test_install_serena.sh`, `bash tests/test_install_edges.sh`, the hook tests in `claude/hooks/tests/` and, for docs-writer changes, `claude/skills/docs-writer/tests/` before pushing.

CI lints every Python file with ruff 0.17.7. Run the same version, so a newer ruff does not reformat code CI accepts: `uvx ruff@0.17.7 check . && uvx ruff@0.17.7 format --check .` (or `pip install ruff==0.17.7`).

## Planted mistakes

Run `python3 -B -m pytest -p no:cacheprovider -qs claude/hooks/tests/test_planted_mistakes.py` for the offline score. It installs the kit in a temporary home and reports catches by layer, missed mistakes and harmless commands refused. CI runs the same test. When a gap closes, remove that case from `NOT_CAUGHT_YET` to protect the new catch.

## Commit messages

Commit messages follow the conventional-commit format. The accepted type set is:

`feat`, `fix`, `refactor`, `docs`, `test`, `chore`, `perf`, `style`, `build`, `ci`, `revert`

The regex is enforced by the [`claude/git-hooks/commit-msg`](claude/git-hooks/commit-msg) git hook — do not duplicate or re-state it here; if you need to know the exact pattern, read the hook.

Subject lines start with a lowercase letter, stay under ~70 characters, and contain no emoji.

## Before you commit

Some paths must never be staged — secrets, workflow metadata, local indices. The canonical list lives at [`claude/config/never-stage.txt`](claude/config/never-stage.txt) and the [`claude/hooks/bash-guard.py`](claude/hooks/bash-guard.py) hook refuses any matching path. The global `pre-commit` and `pre-merge-commit` git hooks refuse them too.

Local-only ignores (editor cruft, scratch files, anything Claude-specific to your machine) belong in `.git/info/exclude`, NOT in `.gitignore`. `.gitignore` is shared with every contributor; `.git/info/exclude` is yours alone.

## No AI attribution

Pull requests, commits, and source files MUST NOT carry AI-tool attribution metadata — the model name, the SDK vendor, the acronym for large language models, the `Co_Authored_By` trailer (written here with underscores so this very sentence does not trip the policy grep), the phrase produced-with-AI, or robot emoji. `scripts/install.sh` turns attribution off in `settings.json`.

## License

pipelinekit is MIT-licensed — see [`LICENSE`](LICENSE) at the repository root.
