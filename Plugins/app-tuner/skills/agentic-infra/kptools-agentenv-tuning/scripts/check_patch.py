"""Validate the reference patch bytes and semantics; optionally git apply --check."""

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

HUNK = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

EXPECTED_TARGET = "src/overlaybd/compact.rs"
REQUIRED_SNIPPETS = (
    b"RAW_COMPACT_BUFFER_BYTES: usize = 1024 * 1024",
    b"CommitArgs::from_writer",
    b"VirtualFileWriter::with_buffer_size",
)


def check_patch_bytes(path):
    """Check the delivered bytes, without silently normalizing line endings."""
    data = path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        raise ValueError(f"{path.name}: UTF-8 BOM is not valid patch input")
    if b"\r" in data:
        raise ValueError(f"{path.name}: expected LF bytes; re-export the original patch or use its eol=lf checkout rule")
    data.decode("utf-8")
    reports = []
    pending = None
    targets = set()
    old_targets = set()
    new_targets = set()

    def finish():
        nonlocal pending
        if pending is None:
            return
        context, deleted, added = pending["context"], pending["deleted"], pending["added"]
        old_count, new_count = context + deleted, context + added
        if (old_count, new_count) != (pending["old_count"], pending["new_count"]):
            raise ValueError(
                f"{path.name}:{pending['line']}: "
                f"header old/new={pending['old_count']}/{pending['new_count']}, "
                f"body old/new={old_count}/{new_count} "
                f"(context={context}, deleted={deleted}, added={added})")
        reports.append(pending)
        pending = None

    for number, line in enumerate(data.splitlines(), 1):
        if line.startswith(b"diff --git "):
            finish()
            targets.add(line.decode("utf-8"))
            continue
        if pending is None and line.startswith(b"--- "):
            old_targets.add(line.decode("utf-8"))
            continue
        if pending is None and line.startswith(b"+++ "):
            new_targets.add(line.decode("utf-8"))
            continue
        header = HUNK.match(line)
        if header:
            finish()
            pending = {
                "line": number,
                "old_count": int(header[2]) if header[2] is not None else 1,
                "new_count": int(header[4]) if header[4] is not None else 1,
                "context": 0, "deleted": 0, "added": 0,
            }
        elif line.startswith(b"@@"):
            raise ValueError(f"{path.name}:{number}: malformed hunk header")
        elif pending is not None:
            if line.startswith(b" "):
                pending["context"] += 1
            elif line.startswith(b"-"):
                pending["deleted"] += 1
            elif line.startswith(b"+"):
                pending["added"] += 1
            elif line == b"\\ No newline at end of file":
                continue
            else:
                finish()
    finish()
    if not reports:
        raise ValueError(f"{path.name}: no unified-diff hunks found")
    if targets != {f"diff --git a/{EXPECTED_TARGET} b/{EXPECTED_TARGET}"}:
        raise ValueError(f"{path.name}: expected exactly one target {EXPECTED_TARGET}, got {sorted(targets)}")
    if old_targets != {f"--- a/{EXPECTED_TARGET}"}:
        raise ValueError(f"{path.name}: inconsistent --- file header, got {sorted(old_targets)}")
    if new_targets != {f"+++ b/{EXPECTED_TARGET}"}:
        raise ValueError(f"{path.name}: inconsistent +++ file header, got {sorted(new_targets)}")
    for snippet in REQUIRED_SNIPPETS:
        if snippet not in data:
            raise ValueError(f"{path.name}: required snippet missing: {snippet!r}")
    digest = hashlib.sha256(data).hexdigest()
    print(f"PATCH {path.name} sha256={digest}", flush=True)
    for report in reports:
        print(f"  hunk@{report['line']}: old/new={report['old_count']}/{report['new_count']} "
              f"context={report['context']} deleted={report['deleted']} added={report['added']} OK", flush=True)
    return digest


def check_apply(patch, repo):
    git = subprocess.run(
        ["git", "apply", "--check", str(patch.resolve())],
        cwd=repo, capture_output=True, text=True)
    if git.returncode != 0:
        raise ValueError(f"git apply --check failed in {repo}:\n{git.stderr.strip()}")
    print(f"APPLY-CHECK {repo}: clean", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("patch", type=Path, help="reference patch file")
    parser.add_argument("--repo", type=Path, help="optional AgentENV root for git apply --check")
    parser.add_argument("--expect-sha256", help="optional expected sha256; mismatch fails")
    args = parser.parse_args()
    digest = check_patch_bytes(args.patch)
    if args.expect_sha256 and digest != args.expect_sha256:
        raise ValueError(f"{args.patch.name}: sha256 {digest} != expected {args.expect_sha256}")
    if args.repo:
        check_apply(args.patch, args.repo)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(2)
