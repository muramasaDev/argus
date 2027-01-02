"""What must never reach the public repository: secrets, personal paths, real order ids, tool trailers.

Runs over the files git tracks and over the messages of commits not yet on main, so it fails before a push does harm.
The pre-push hook in scripts/hooks runs this file alone.
"""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKIP = ("src/argus/live/static/vendor/", "tests/test_public.py")
BINARY = (".woff2", ".png", ".ico", ".jpg", ".svg", ".zip")

# name -> pattern. Kept narrow: a false alarm that gets ignored is worse than none.
FORBIDDEN = {
    "home directory path": re.compile(r"[A-Za-z]:\\Users\\(?!\$|<|%)[A-Za-z0-9._-]+|/(?:home|Users)/(?!\$|<)[a-z][a-z0-9._-]+/"),
    "personal e-mail address": re.compile(r"[A-Za-z0-9._%+-]+@(?:gmail|naver|daum|kakao|hanmail|outlook|hotmail|icloud)\.[a-z.]+"),
    "private key block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "cloud or code-host token": re.compile(r"AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|xox[abp]-[A-Za-z0-9-]{20,}|sk-[A-Za-z0-9_-]{32,}"),
    "order id (UUID)": re.compile(r"(?<![:/=])\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"),   # one inside a URL is a document id
    "public IP address": re.compile(r"(?<![\w.])(?!127\.0\.0\.1|0\.0\.0\.0|10\.|192\.168\.)(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}(?![\d.%])"),
}
# An assignment of a long literal to a name that says it is a secret. Reading a variable or an env name is fine.
SECRET_ASSIGN = re.compile(r"""(?i)\b(?:access|secret|api)[_-]?key\b\s*[:=]\s*["'][A-Za-z0-9+/=_-]{24,}["']""")
TRAILER = re.compile(r"(?im)^co-authored-by:|generated with")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True).stdout


def tracked() -> list[str]:
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    return [f for f in git("ls-files").splitlines() if not f.startswith(SKIP) and not f.endswith(BINARY)]


def test_tracked_files_hold_no_secret_or_personal_data():
    found = []
    for name in tracked():
        path = ROOT / name
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for label, pattern in {**FORBIDDEN, "secret assigned as a literal": SECRET_ASSIGN}.items():
            for m in pattern.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                found.append(f"{name}:{line}: {label}")
    assert not found, "\n".join(found[:20])


def local_words():
    """Words that must not be published, one regular expression a line, kept outside the repository."""
    words = ROOT / ".git" / "info" / "private-words"
    return [re.compile(x.strip(), re.I) for x in words.read_text(encoding="utf-8").splitlines() if x.strip()] if words.exists() else []


def test_tracked_files_hold_no_word_from_the_local_list():
    names, patterns = tracked(), local_words()
    if not patterns:
        pytest.skip("no local word list")
    found = []
    for name in names:
        path = ROOT / name
        if not path.is_file() or name == "tests/test_public.py":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern in patterns:
            for m in pattern.finditer(text):
                found.append(f"{name}:{text.count(chr(10), 0, m.start()) + 1}")
    assert not found, "\n".join(found[:20])


def test_nothing_sensitive_is_tracked_by_name():
    bad = [f for f in tracked() if f.startswith(("data/", "data-server/")) or f == "config/live.toml"
           or f.endswith((".env", ".pem", ".key", ".pfx", ".jsonl", ".log")) or "upbit-keys" in f]
    assert not bad, bad


def test_commit_messages_carry_no_tool_trailer():
    tracked()
    try:
        log = git("log", "--format=%H%n%B%x00", "origin/main..HEAD")
    except subprocess.CalledProcessError:
        pytest.skip("origin/main is not known here")
    patterns = [TRAILER, *local_words()]
    bad = [entry.strip().split("\n", 1)[0][:12] for entry in log.split("\x00") if any(p.search(entry) for p in patterns)]
    assert not bad, f"commit messages mention a tool or carry a trailer: {bad}"


def test_the_patterns_catch_what_they_are_for():
    hit = lambda label, s: bool(FORBIDDEN[label].search(s))
    assert hit("home directory path", "C:" + "\\Users\\" + "someone\\x") and hit("home directory path", "/" + "home/" + "someone/x")
    assert not hit("home directory path", "$env:LOCALAPPDATA\\argus") and not hit("home directory path", "/home/$USER/x")
    assert hit("personal e-mail address", "name" + "@" + "gmail.com") and not hit("personal e-mail address", "1+user@users.noreply.github.com")
    assert hit("order id (UUID)", "9ca023a5-" + "851b-4fec-9f0a-48cd83c2eaae") and not hit("order id (UUID)", "doi:10.1080/17470215208416600")
    assert hit("public IP address", "host 8." + "8.8.8 ok") and not hit("public IP address", "127.0.0.1:8787") and not hit("public IP address", "v4.2.3.1")
    assert SECRET_ASSIGN.search('secret_key = "' + "A" * 40 + '"') and not SECRET_ASSIGN.search("secret_key = os.environ[NAME]")
    assert TRAILER.search("Fix\n\nCo-Authored-By: someone") and not TRAILER.search("Order chart: position status box")


def test_commits_are_authored_under_the_account_name():
    """History carries the account name only. A commit made with another git identity would put a personal name back."""
    tracked()
    names = set(git("log", "--format=%an%n%cn", "HEAD").split()) - {"GitHub"}
    assert names == {"muramasaDev"}, f"author or committer names found: {sorted(names)}"
