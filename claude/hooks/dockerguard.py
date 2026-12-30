"""Check Docker and Podman bind mounts and privileged containers.

bash-guard.py loads this module only for docker and podman commands and
passes in its Block and Ask classes.
"""

from __future__ import annotations

import os
import re

HOME = os.path.expanduser("~")
SENSITIVE_EXACT = {
    "/",
    "/home",
    "/etc",
    "/root",
    "/var",
    "/usr",
    "/boot",
    "/proc",
    "/sys",
    "/dev",
    "/run",
    "/var/run/docker.sock",
    "/run/docker.sock",
    HOME,
}
SENSITIVE_TREES = ["/etc", "/root", "/proc", "/sys", "/dev", "/boot"] + [
    os.path.join(HOME, d)
    for d in (
        ".ssh",
        ".aws",
        ".azure",
        ".gnupg",
        ".kube",
        ".config",
        ".docker",
        ".claude",
        ".git-credentials",
        ".npmrc",
    )
]
# Mount sources are compared after symlink resolution, so the lists also need
# the resolved spellings: on macOS /etc and /var are links into /private.
SENSITIVE_EXACT |= {os.path.realpath(p) for p in SENSITIVE_EXACT}
SENSITIVE_TREES += [os.path.realpath(p) for p in SENSITIVE_TREES]


def host_path(src: str, cwd: str, Block: type) -> str | None:
    """Resolve a bind-mount source; None means it is a named volume."""
    if not src or not (src[0] in "/.~$" or src.startswith("${")):
        return None
    src = re.sub(r"^\$\{?HOME\}?", HOME, src)
    src = re.sub(r"^\$\{?PWD\}?|^\$\(pwd\)", cwd, src)
    if "$" in src or "`" in src:
        raise Block(
            f"docker mount source '{src}' has an unresolved variable",
            "docker.mount-variable",
        )
    return os.path.realpath(os.path.join(cwd, os.path.expanduser(src)))


def check(argv: list[str], cwd: str, Block: type, Ask: type) -> None:
    args = argv[1:]
    if args[:1] == ["container"]:
        args = args[1:]
    if not args or args[0] not in ("run", "create"):
        return
    sources: list[str] = []
    privileged = False
    # ponytail: scans every token instead of modelling docker's option table, so a
    # `-v src:dst` after the image name is also checked (harmless over-match).
    i = 1
    while i < len(args):
        a = args[i]
        if a == "--privileged" or a.startswith("--privileged="):
            privileged = a in ("--privileged", "--privileged=true")
        elif a in ("-v", "--volume", "--mount"):
            val = args[i + 1] if i + 1 < len(args) else ""
            i += 1
            sources.append(mount_source(a, val))
        elif a.startswith(("--volume=", "--mount=")):
            key, val = a.split("=", 1)
            sources.append(mount_source(key, val))
        elif a.startswith("-v") and len(a) > 2:
            sources.append(mount_source("-v", a[2:]))
        i += 1
    for src in sources:
        hp = host_path(src, cwd, Block)
        if hp is None:
            continue
        if hp in SENSITIVE_EXACT or any(
            hp == t or hp.startswith(t + "/") for t in SENSITIVE_TREES
        ):
            raise Block(
                f"docker mount of sensitive host path '{hp}' is not allowed",
                "docker.mount-sensitive",
            )
    if privileged:
        raise Ask(
            "docker --privileged gives the container full host access",
            "docker.privileged",
        )


def mount_source(flag: str, val: str) -> str:
    if flag == "--mount":
        for kv in val.split(","):
            k, _, v = kv.partition("=")
            if k in ("source", "src"):
                return v if v.startswith(("/", ".", "~", "$")) else ""
        return ""
    return val.split(":", 1)[0] if ":" in val else ""
