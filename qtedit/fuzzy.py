"""Fuzzy matching for the quick pickers: the letters of the query in
order anywhere in the text ("mwin" finds main_window.py), scored like fzf:
a letter at the start of the text or of a word (after / _ - . or a space,
or an upper-case letter after a lower-case one) counts more, a run of
consecutive letters counts more, gaps cost a little."""

import os
import subprocess
import threading

SCORE_MATCH = 16
BONUS_BOUNDARY = 10
BONUS_CAMEL = 9
BONUS_FIRST = 12
BONUS_CONSECUTIVE = 6
PENALTY_GAP_START = 3
PENALTY_GAP = 1
SEPARATORS = "/\\_-. :"
MAX_TEXT = 512


def _bonus(text, index):
    if index == 0:
        return BONUS_FIRST
    before, char = text[index - 1], text[index]
    if before in SEPARATORS:
        return BONUS_BOUNDARY
    if before.islower() and char.isupper():
        return BONUS_CAMEL
    if not before.isdigit() and char.isdigit():
        return BONUS_CAMEL
    return 0


def match(query, text):
    """(score, positions), or (0, None) if the letters of query (spaces
    ignored, lower case matching either case) are not all in text in
    order. An upper-case letter in the query must match exactly."""
    query = "".join(query.split())
    if not query:
        return 0, []
    text = text[:MAX_TEXT]
    folded = text.lower()
    # Quick check, and the window the match has to lie in.
    start = 0
    for char in query:
        found = _find(text, folded, char, start)
        if found < 0:
            return 0, None
        start = found + 1
    n, m = len(text), len(query)
    bonuses = [_bonus(text, i) for i in range(n)]
    neg = float("-inf")
    # best[i][j]: best score with query[:i+1] matched, query[i] at text[j].
    best = [[neg] * n for _ in range(m)]
    run = [[0] * n for _ in range(m)]
    origin = [[-1] * n for _ in range(m)]
    for i, char in enumerate(query):
        carry, carry_from = neg, -1
        for j in range(n):
            if i > 0 and j > 0:
                previous = best[i - 1][j - 1]
                # Moving the best earlier match one step further costs
                # a gap penalty per skipped letter.
                if carry != neg:
                    carry -= PENALTY_GAP
                if previous != neg and previous - PENALTY_GAP_START > carry:
                    carry, carry_from = previous - PENALTY_GAP_START, j - 1
            if not _equal(text[j], folded[j], char):
                continue
            score = SCORE_MATCH + bonuses[j]
            if i == 0:
                best[i][j] = score - min(j, 15) * PENALTY_GAP * 0.5
                run[i][j] = 1
                continue
            options = []
            if j > 0 and best[i - 1][j - 1] != neg:
                length = run[i - 1][j - 1] + 1
                consecutive = best[i - 1][j - 1] + score + BONUS_CONSECUTIVE + max(
                    bonuses[j - length + 1], 0) // 2
                options.append((consecutive, length, j - 1))
            if carry != neg and carry_from >= 0 and carry_from != j - 1:
                options.append((carry + score, 1, carry_from))
            if options:
                value, length, came = max(options)
                best[i][j], run[i][j], origin[i][j] = value, length, came
    last = max(range(n), key=lambda j: best[m - 1][j])
    if best[m - 1][last] == neg:
        return 0, None
    positions = [last]
    for i in range(m - 1, 0, -1):
        positions.append(origin[i][positions[-1]])
    positions.reverse()
    if any(p < 0 for p in positions):
        return 0, None
    return max(best[m - 1][last], 1), positions


def _find(text, folded, char, start):
    if char.isupper():
        return text.find(char, start)
    return folded.find(char, start)


def _equal(original, folded, char):
    return original == char if char.isupper() else folded == char


def score(query, text):
    return match(query, text)[0]


def normalized(query, text):
    """The score from 0 to 1: 1 for the best possible match of a query of
    this length."""
    value = score(query, text)
    if not value:
        return 0.0
    length = len("".join(query.split()))
    ideal = length * (SCORE_MATCH + BONUS_CONSECUTIVE) + BONUS_FIRST + BONUS_BOUNDARY
    return min(1.0, value / ideal)


def path_score(query, path):
    """Score for a file path: a match in the base name counts double, so
    that the file whose name matches wins over a file in a matching
    folder."""
    whole = normalized(query, path)
    if not whole:
        return 0.0
    name = normalized(query, os.path.basename(path.rstrip("/\\")))
    return (whole + 2 * name) / 3 if name else whole * 0.6


class IgnoredPaths:
    """The files and folders git ignores under a work tree (.gitignore,
    .git/info/exclude and the global excludes file), from `git ls-files
    --others --ignored --exclude-standard --directory`, kept until the
    index or a .gitignore at the top changes."""

    def __init__(self):
        self.lock = threading.Lock()
        self.entries = {}

    @staticmethod
    def work_tree(path):
        current = os.path.abspath(path)
        while True:
            if os.path.exists(os.path.join(current, ".git")):
                return current
            parent = os.path.dirname(current)
            if parent == current:
                return None
            current = parent

    @staticmethod
    def _stamp(root):
        stamp = []
        for name in (".gitignore", os.path.join(".git", "index"),
                     os.path.join(".git", "info", "exclude")):
            try:
                stamp.append(os.stat(os.path.join(root, name)).st_mtime_ns)
            except OSError:
                stamp.append(0)
        return tuple(stamp)

    def for_root(self, root, env=None):
        """(work tree, set of ignored paths relative to it, folders with a
        trailing /), or (None, empty set) outside a work tree or without
        git."""
        top = self.work_tree(root)
        if top is None:
            return None, frozenset()
        stamp = self._stamp(top)
        with self.lock:
            cached = self.entries.get(top)
        if cached is not None and cached[0] == stamp:
            return top, cached[1]
        try:
            result = subprocess.run(
                ["git", "-C", top, "ls-files", "-z", "--others", "--ignored",
                 "--exclude-standard", "--directory"],
                capture_output=True, timeout=10, env=env)
        except (OSError, subprocess.TimeoutExpired):
            return None, frozenset()
        if result.returncode != 0:
            return None, frozenset()
        ignored = frozenset(
            item.decode("utf-8", "surrogateescape")
            for item in result.stdout.split(b"\0") if item)
        with self.lock:
            self.entries[top] = (stamp, ignored)
        return top, ignored

    @staticmethod
    def is_ignored(top, ignored, path, is_dir):
        if not ignored or top is None:
            return False
        relative = os.path.relpath(path, top).replace(os.sep, "/")
        if relative.startswith(".."):
            return False
        if relative == ".git" or relative.startswith(".git/"):
            return True
        return (relative + "/" if is_dir else relative) in ignored


IGNORED = IgnoredPaths()
