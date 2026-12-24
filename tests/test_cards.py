"""Tests for scripts/profile_cards.py with a stand-in for GitHub.

They contact nothing: every request the script makes is answered from a table.
Keep this file in a tests/ folder next to scripts/ in the profile repository
and run it with:  python tests/test_cards.py
"""
import contextlib
import datetime as dt
import email.message
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
import urllib.response
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
# The script is looked for next to this file's folder first (tests/ beside scripts/),
# then beside this file, then where it sat when these tests were written.
SCRIPT = next((p for p in (
    os.path.join(HERE, "..", "scripts", "profile_cards.py"),
    os.path.join(HERE, "scripts", "profile_cards.py"),
    os.path.join(HERE, "..", "profile-cards-v2", "scripts", "profile_cards.py"),
) if os.path.exists(p)), None)
if SCRIPT is None:
    raise SystemExit("profile_cards.py not found: keep this file in a tests/ folder next to scripts/")
spec = importlib.util.spec_from_file_location("profile_cards", SCRIPT)
pc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pc)

L, O = "octo-user", "octo-org"
NOW = dt.datetime(2026, 12, 11, 12, 0, tzinfo=dt.timezone.utc)
API = pc.API


def repo(full, private=False, fork=False, stars=0, has_issues=True, has_pull_requests=True):
    return {"full_name": full, "private": private, "fork": fork,
            "stargazers_count": stars, "has_issues": has_issues,
            "has_pull_requests": has_pull_requests,
            "owner": {"login": full.split("/")[0]}}


def above(path):
    """The folders a path lies in, from the nearest one up."""
    while "/" in path:
        path = path.rpartition("/")[0]
        yield path


FILE, PROGRAM, LINK, SUBMODULE = "100644", "100755", "120000", "160000"
HEAD_A, HEAD_P = "a" * 40, "b" * 40        # the commits the default branches stand at
LINES_A = {                                # 130 lines count
    "main.go": (100, "Go", False, FILE),
    "run-it.sh": (7, "Shell", False, PROGRAM),
    "inner/worker.go": (20, "Go", False, FILE),
    "inner/deeper/deepest/helper.go": (3, "Go", False, FILE),
    "inner/made-by-tool.go": (1001, "Go", True, FILE),
    "notes.md": (1002, "Markdown", False, FILE),
    "no-language": (1003, None, False, FILE),
    "shortcut.go": (1004, "Go", False, LINK),
    "borrowed-module": (1005, "Go", False, SUBMODULE),
    "vendor/their-lib/theirs.go": (1006, "Go", False, FILE),
}
LINES_P = {                                # 10 lines count
    "tool.sh": (4, "Shell", False, FILE),
    "pages/first.html": (6, "HTML", False, FILE),
}
# What no log, card or error may hold: the names of files and folders.
PRIVATE_WORDS = sorted({part for files in (LINES_A, LINES_P) for path in files
                        for part in [path] + path.split("/")})


class Fake:
    """Answers requests from a table keyed by path and query."""

    def __init__(self):
        self.table = {}
        self.search = {}
        self.log = []
        self.graphql_user = {
            "name": "Octo User", "followers": {"totalCount": 3},
            "repositoryDiscussions": {"totalCount": 2},
            "repositoryDiscussionComments": {"totalCount": 1},
            "contributionsCollection": {"contributionYears": [2026, 2025],
                                        "totalPullRequestReviewContributions": 4}}
        self.calendar = {2025: 10, 2026: 20}
        self.fail_once = {}
        self.files = {}
        self.sizes = {}                  # the bytes of a file, when they matter
        self.asked = []                  # the variables of each request for line counts
        self.spoil = lambda data: data   # a test's way to damage the line counts

    def put(self, path, params, body, status=200, link=None):
        key = path + ("?" + urllib.parse.urlencode(params) if params else "")
        headers = {"link": link} if link else {}
        self.table[key] = (status, headers, json.dumps(body))

    def hold(self, full, files, sha):
        """Puts files in a repository whose list of commits starts with `sha`,
        as {path: (lines, language, generated, mode)}."""
        self.files[full] = files
        commits = "/repos/%s/commits?per_page=100" % full
        status, headers, listed = self.table[commits]
        listed = json.loads(listed)
        listed = [dict(commit, sha=sha if place == 0 else "0" * 40)
                  for place, commit in enumerate(listed)]
        self.table[commits] = (status, headers, json.dumps(listed))
        tree = [{"path": path, "mode": mode, "type": "commit"} if mode == SUBMODULE else
                {"path": path, "mode": mode, "type": "blob", "size": self.sizes.get(path, 1000)}
                for path, (_, _, _, mode) in files.items()]
        tree += [{"path": folder, "mode": "040000", "type": "tree"}
                 for folder in sorted({up for path in files for up in above(path)})]
        self.put("/repos/%s/git/trees/%s" % (full, sha), {"recursive": 1},
                 {"sha": sha, "tree": tree, "truncated": False})

    def entries(self, full, folder):
        """What GitHub's GraphQL API says of one folder: its files and links,
        its submodules and its subfolders."""
        found = {}
        for path, (lines, language, generated, _) in self.files[full].items():
            parent, _, name = path.rpartition("/")
            if parent == folder:
                found[name] = {"name": name, "lineCount": lines, "isGenerated": generated,
                               "language": {"name": language} if language else None}
            for up in above(path):
                parent, _, name = up.rpartition("/")
                if parent == folder:
                    found[name] = {"name": name, "lineCount": None, "isGenerated": False,
                                   "language": None}
        return {"entries": list(found.values())} if found else None

    def send(self, method, url, body):
        assert url.startswith(API + "/"), url
        key = url[len(API):]
        self.log.append((method, key))
        if key in self.fail_once:
            return self.fail_once.pop(key)
        if method == "POST" and key == "/graphql":
            query = json.loads(body)["query"]
            if "lineCount" in query:
                given = json.loads(body)["variables"]
                self.asked.append(given)
                full = "%s/%s" % (given["owner"], given["name"])
                data = {"repository": {
                    key: self.entries(full, expression.partition(":")[2])
                    for key, expression in given.items() if key not in ("owner", "name")}}
                return 200, {}, json.dumps({"data": self.spoil(data)})
            if "contributionCalendar" in query:
                data = {"user": {"y%d" % y: {"contributionCalendar": {"totalContributions": n}}
                                 for y, n in self.calendar.items()}}
                for y in self.calendar:
                    assert 'from: "%d-01-01T00:00:00Z"' % y in query
            else:
                data = {"user": self.graphql_user}
            return 200, {}, json.dumps({"data": data})
        if key.startswith("/search/"):
            parts = urllib.parse.urlsplit(key)
            q = urllib.parse.parse_qs(parts.query)
            answer = self.search.get((parts.path, q["q"][0]))
            if answer is None:
                return 422, {}, json.dumps({"message": "Validation Failed"})
            total, items, incomplete = answer
            per, page = int(q["per_page"][0]), int(q["page"][0])
            chunk = items[(page - 1) * per: page * per]
            return 200, {}, json.dumps({"total_count": total, "items": chunk,
                                        "incomplete_results": incomplete})
        if key in self.table:
            return self.table[key]
        return 404, {}, json.dumps({"message": "Not Found"})


def standard():
    f = Fake()
    one, hundred = {"per_page": 1}, {"per_page": 100}
    f.put("/orgs/%s/repos" % O, {"type": "all", "sort": "full_name", "per_page": 100},
          [repo(O + "/alpha-secret", private=True, stars=2),
           repo(O + "/beta-fork", fork=True, stars=50, has_issues=False),
           repo(O + "/empty-secret", private=True, has_issues=False)])
    f.put("/users/%s/repos" % L, {"type": "owner", "sort": "full_name", "per_page": 100},
          [repo(L + "/" + L, stars=1)])

    a = "/repos/%s/alpha-secret" % O
    f.put(a + "/languages", None, {"Go": 9000, "Shell": 1000})
    mine_new = {"author": {"login": L}, "commit": {"author": {"date": "2026-12-01T00:00:00Z"}}}
    mine_old = {"author": {"login": L.upper()}, "commit": {"author": {"date": "2019-12-01T00:00:00Z"}}}
    theirs = {"author": {"login": "someone"}, "commit": {"author": {"date": "2026-12-02T00:00:00Z"}}}
    unlinked = {"author": None, "commit": {"author": {"date": "2026-12-02T00:00:00Z"}}}
    f.put(a + "/commits", {"per_page": 100}, [theirs, mine_new] + [mine_old] * 30,
          link='<%s/repositories/7/commits?per_page=100&page=2>; rel="next"' % API)
    f.put("/repositories/7/commits", {"per_page": 100, "page": 2}, [unlinked] + [mine_old] * 25)
    f.put(a + "/pulls", {"state": "all", "per_page": 100},
          [{"number": 1, "user": {"login": L}, "merged_at": "2026-01-02T00:00:00Z",
            "created_at": "2026-01-01T00:00:00Z"},
           {"number": 2, "user": {"login": L.upper()}, "merged_at": None,
            "created_at": "2026-02-01T00:00:00Z"},
           {"number": 3, "user": {"login": "dependabot[bot]"}, "merged_at": None,
            "created_at": "2026-02-01T00:00:00Z"}],
          link='<%s%s/pulls?state=all&per_page=100&page=2>; rel="next"' % (API, a))
    f.put(a + "/pulls", {"state": "all", "per_page": 100, "page": 2},
          [{"number": 4, "user": {"login": L}, "merged_at": None,
            "created_at": "2024-02-01T00:00:00Z"},
           {"number": 9, "user": None, "merged_at": None, "created_at": "2024-02-01T00:00:00Z"}])
    f.put(a + "/issues", {"state": "all", "per_page": 100},
          [{"number": 1, "user": {"login": L}, "pull_request": {}},
           {"number": 5, "user": {"login": L}, "created_at": "2020-01-01T00:00:00Z"},
           {"number": 6, "user": {"login": "someone"}, "created_at": "2020-01-01T00:00:00Z"},
           {"number": 7, "user": {"login": "someone"}, "created_at": "2020-01-01T00:00:00Z"}])
    f.put(a + "/issues/comments", hundred,
          [{"user": {"login": L}, "issue_url": API + a + "/issues/3"},
           {"user": {"login": L}, "issue_url": API + a + "/issues/6"},
           {"user": {"login": L}, "issue_url": API + a + "/issues/1"},
           {"user": {"login": "someone"}, "issue_url": API + a + "/issues/7"}])
    f.put(a + "/pulls/comments", hundred,
          [{"user": {"login": L}, "pull_request_url": API + a + "/pulls/3"}])
    f.put(a + "/pulls/3/reviews", hundred,
          [{"user": {"login": "someone"}, "state": "APPROVED"},
           {"user": {"login": L}, "state": "PENDING"},
           {"user": {"login": L}, "state": "COMMENTED"},
           {"user": {"login": L}, "state": "APPROVED"}])
    f.put(a + "/pulls/9/reviews", hundred, [])

    b = "/repos/%s/beta-fork" % O
    f.put(b + "/pulls", {"state": "all", "per_page": 100},
          [{"number": 1, "user": {"login": L}, "merged_at": "2026-03-01T00:00:00Z",
            "created_at": "2026-03-01T00:00:00Z"}])

    e = "/repos/%s/empty-secret" % O
    f.put(e + "/languages", None, {})
    f.put(e + "/commits", {"per_page": 100},
          {"message": "Git Repository is empty."}, status=409)
    f.put(e + "/pulls", {"state": "all", "per_page": 100}, [])

    p = "/repos/%s/%s" % (L, L)
    f.put(p + "/languages", None, {"Shell": 500, "Go": 500, "Zzz-unknown": 100,
                                   "HTML": 50, "CSS": 40, "Python": 30, "Ruby": 1})
    f.put(p + "/commits", {"per_page": 100},
          [{"author": {"login": L}, "commit": {"author": {"date": "2021-01-01T00:00:00Z"}}}])
    f.put(p + "/pulls", {"state": "all", "per_page": 100}, [])
    f.put(p + "/issues", {"state": "all", "per_page": 100}, [])

    out = "-user:%s -org:%s" % (L, O)
    old, new = "2020-05-05T00:00:00Z", "2026-11-11T00:00:00Z"
    f.search[("/search/issues", "author:%s type:pr %s" % (L, out))] = (
        2, [{"repository_url": API + "/repos/Other/Proj", "created_at": old},
            {"repository_url": API + "/repos/other/proj", "created_at": new}], False)
    f.search[("/search/issues", "author:%s type:pr is:merged %s" % (L, out))] = (1, [], False)
    f.search[("/search/issues", "author:%s type:issue %s" % (L, out))] = (
        3, [{"repository_url": API + "/repos/x/one", "created_at": old},
            {"repository_url": API + "/repos/x/two", "created_at": old},
            {"repository_url": API + "/repos/x/two", "created_at": old}], False)
    f.search[("/search/issues", "commenter:%s -author:%s type:pr %s" % (L, L, out))] = (5, [], False)
    f.search[("/search/issues", "reviewed-by:%s -author:%s type:pr %s" % (L, L, out))] = (6, [], False)
    f.search[("/search/issues", "commenter:%s -author:%s type:issue %s" % (L, L, out))] = (12, [], False)
    # commits by the account in the three repositories found above
    f.search[("/search/commits", "author:%s repo:other/proj" % L)] = (
        6, [{"commit": {"author": {"date": old}}}], False)
    f.search[("/search/commits", "author:%s repo:x/one" % L)] = (
        1, [{"commit": {"author": {"date": new}}}], False)
    f.search[("/search/commits", "author:%s repo:x/two" % L)] = (0, [], False)
    # the files at the head of the default branches
    f.hold(O + "/alpha-secret", LINES_A, HEAD_A)
    f.hold(L + "/" + L, LINES_P, HEAD_P)
    return f


def run(fake, env=None, folder=None):
    folder = folder or tempfile.mkdtemp()
    environ = {"STATS_TOKEN": "t0ken", "STATS_LOGIN": L, "STATS_ORG": O, "STATS_OUT": folder}
    environ.update(env or {})
    text = io.StringIO()
    gh = pc.GitHub("t0ken", send=fake.send, sleep=lambda s: fake.log.append(("SLEEP", s)))
    code = pc.main(environ=environ, gh=gh, now=NOW, out=text)
    return code, text.getvalue(), folder


class Counting(unittest.TestCase):
    def test_full_run(self):
        fake = standard()
        code, text, folder = run(fake)
        self.assertEqual(code, 0, text)
        rows = dict(line.strip().split(": ", 1) for line in text.splitlines()
                    if line.startswith("  "))
        self.assertEqual(rows["Total Stars Earned"], "3")          # 2 + 1, fork's 50 left out
        self.assertEqual(rows["Total Contributions"], "30")        # 10 + 20
        self.assertEqual(rows["Total Commits"], "64")              # 56 in alpha + 1 personal, and 6 + 1 elsewhere
        self.assertEqual(rows["Total Lines of Code"], "140")       # 130 in alpha + 10 personal
        self.assertEqual(rows["Total PRs"], "6")                   # 3 alpha + 1 fork + 2 elsewhere
        self.assertEqual(rows["Total PRs Merged"], "3")            # 1 + 1 + 1
        self.assertEqual(rows["Merged PRs Percentage"], "50.00 %")
        self.assertEqual(rows["Total PRs Reviewed"], "4")
        self.assertEqual(rows["Total Issues"], "4")                # 1 + 3 elsewhere
        self.assertEqual(rows["Total Discussions Started"], "2")
        self.assertEqual(rows["Total Discussions Answered"], "1")
        self.assertEqual(rows["PRs Commented"], "6")               # PR 3 + 5 elsewhere
        self.assertEqual(rows["PRs Reviewed"], "7")                # PR 3 + 6 elsewhere
        self.assertEqual(rows["Issues Commented"], "13")           # issue 6 + 12 elsewhere
        # alpha (org) + other/proj + x/one + x/two; personal and fork left out
        self.assertEqual(rows["Contributed to (all time)"], "4")
        # alpha (commit this month) + other/proj (new PR) + x/one (new commit)
        self.assertEqual(rows["Contributed to (last year)"], "3")
        self.assertIn("Every figure was read, with ", text)
        self.assertNotIn("repositories", text)
        for name in ("stats.svg", "top-langs.svg"):
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                svg = handle.read()
            self.assertTrue(svg.startswith("<svg "))
            self.assertNotIn("alpha-secret", svg)
            self.assertNotIn(".new", "".join(os.listdir(folder)))
        for name in ("alpha-secret", "empty-secret", "beta-fork"):
            self.assertNotIn(name, text)

    def test_fork_gets_no_language_or_commit_request(self):
        fake = standard()
        run(fake)
        asked = [key for _, key in fake.log]
        self.assertFalse([k for k in asked if "beta-fork/languages" in k or "beta-fork/commits" in k])
        self.assertFalse([k for k in asked if "beta-fork/issues" in k])   # has_issues is off

    def test_repository_with_pull_requests_off_is_not_asked_for_them(self):
        # GitHub answers 404 for the pull requests of such a repository, as it
        # did for the profile repository once its pull requests were switched off.
        fake = standard()
        fake.put("/users/%s/repos" % L, {"type": "owner", "sort": "full_name", "per_page": 100},
                 [repo(L + "/" + L, stars=1, has_issues=False, has_pull_requests=False)])
        del fake.table["/repos/%s/%s/pulls?state=all&per_page=100" % (L, L)]
        code, text, _ = run(fake)
        self.assertEqual(code, 0, text)
        asked = [key for _, key in fake.log]
        self.assertFalse([k for k in asked if k.startswith("/repos/%s/%s/pulls" % (L, L))])
        self.assertFalse([k for k in asked if k.startswith("/repos/%s/%s/issues" % (L, L))])

    def test_repository_without_the_setting_is_still_asked_for_pull_requests(self):
        fake = standard()
        bare = repo(L + "/" + L, stars=1)
        del bare["has_pull_requests"]
        fake.put("/users/%s/repos" % L, {"type": "owner", "sort": "full_name", "per_page": 100}, [bare])
        code, text, _ = run(fake)
        self.assertEqual(code, 0, text)
        self.assertIn(("GET", "/repos/%s/%s/pulls?state=all&per_page=100" % (L, L)), fake.log)

    def test_no_comment_requests_without_other_peoples_items(self):
        fake = standard()
        run(fake)
        asked = [key for _, key in fake.log]
        self.assertFalse([k for k in asked if "%s/%s/issues/comments" % (L, L) in k])
        self.assertTrue([k for k in asked if "alpha-secret/issues/comments" in k])

    def test_languages(self):
        fake = standard()
        _, text, folder = run(fake)
        line = [l for l in text.splitlines() if "Languages:" in l][0]
        # Go 9500, Shell 1500, Zzz 100, HTML 50, CSS 40 of 11190 shown
        self.assertIn("Go 84.90%", line)
        self.assertIn("Shell 13.40%", line)
        self.assertIn("Zzz-unknown 0.89%", line)
        self.assertIn("CSS 0.36%", line)
        self.assertNotIn("Python", line)
        with open(os.path.join(folder, "top-langs.svg"), encoding="utf-8") as handle:
            svg = handle.read()
        self.assertEqual(svg.count("<circle"), 10)   # five dots and five arcs
        self.assertIn(pc.DEFAULT_LANG_COLOR, svg)


def lines_of(fake):
    """The new row's figure in a run that must succeed."""
    code, text, _ = run(fake)
    assert code == 0, text
    return [line.split(": ")[1] for line in text.splitlines()
            if line.startswith("  Total Lines of Code: ")][0]


class CountingLines(unittest.TestCase):
    def one_repository(self, files, languages=("Go",), sizes=()):
        """A run where only alpha-secret holds files that can count."""
        fake = standard()
        fake.sizes = dict(sizes)
        fake.put("/repos/%s/alpha-secret/languages" % O, None, {name: 1 for name in languages})
        fake.hold(O + "/alpha-secret", files, HEAD_A)
        fake.put("/repos/%s/%s/languages" % (L, L), None, {})
        return fake

    def test_folders_inside_folders(self):
        files = {"a.go": (1, "Go", False, FILE),
                 "one/b.go": (20, "Go", False, FILE),
                 "one/two/three/four/five/c.go": (300, "Go", False, FILE),
                 "other/two/d.go": (400, "Go", False, PROGRAM)}
        self.assertEqual(lines_of(self.one_repository(files)), "721")

    def test_what_counts_nothing(self):
        plain = (500, "Go", False, FILE)
        self.assertEqual(lines_of(self.one_repository(
            {"main.go": (100, "Go", False, FILE), "more.go": plain})), "600")
        for path, entry in (
                ("generated.go", (500, "Go", True, FILE)),
                ("other-language.md", (500, "Markdown", False, FILE)),
                ("unnamed.py", (500, "Python", False, FILE)),
                ("without-language", (500, None, False, FILE)),
                ("link.go", (500, "Go", False, LINK)),
                ("module", (500, "Go", False, SUBMODULE)),
                ("vendor/lib/x.go", plain),
                ("web/node_modules/lib/x.go", plain),
                ("src/third_party/x.go", plain)):
            with self.subTest(path):
                self.assertEqual(lines_of(self.one_repository(
                    {"main.go": (100, "Go", False, FILE), path: entry})), "100")

    def test_a_folder_that_only_sounds_borrowed_counts(self):
        for path in ("vendoring/x.go", "vendor.go", "src/distance/x.go", "app/dependencies/x.go"):
            with self.subTest(path):
                self.assertEqual(lines_of(self.one_repository(
                    {path: (500, "Go", False, FILE)})), "500")

    def test_a_file_without_a_count_that_does_not_count_stops_nothing(self):
        files = {"main.go": (100, "Go", False, FILE), "photo.png": (None, None, False, FILE),
                 "data.json": (None, "JSON", False, FILE), "made.go": (None, "Go", True, FILE)}
        self.assertEqual(lines_of(self.one_repository(files)), "100")

    def test_a_language_counts_with_the_one_it_belongs_to(self):
        files = {"a.ts": (1, "TypeScript", False, FILE), "b.tsx": (20, "TSX", False, FILE),
                 "c.fish": (300, "fish", False, FILE), "d.erb": (4000, "HTML+ERB", False, FILE)}
        for languages, lines in ((("TypeScript",), "21"), (("TypeScript", "Shell"), "321"),
                                 (("Shell",), "300"), (("HTML",), "4k"), (("TSX",), "20")):
            with self.subTest(languages):
                self.assertEqual(lines_of(self.one_repository(files, languages)), lines)

    def test_language_pairs(self):
        # GitHub's figures name only the second of a pair, so no pair leads to another
        self.assertFalse(set(pc.LANG_GROUPS) & set(pc.LANG_GROUPS.values()))
        self.assertIn("ebda35ed17a8c60935e25f0a9845507b1417e479", pc.__doc__)

    ZEROED = ("At least one file over 1 MB had no line count from GitHub and was counted "
              "as zero lines.")

    def test_a_file_over_1_mb_without_a_line_count_is_zero_lines(self):
        for count in (None, 0):
            with self.subTest(count):
                fake = self.one_repository(
                    {"main.go": (100, "Go", False, FILE), "inner/huge.go": (count, "Go", False, FILE),
                     "inner/vast.go": (count, "Go", False, FILE)},
                    sizes={"inner/huge.go": 1024 * 1024 + 1, "inner/vast.go": 9876543})
                code, text, folder = run(fake)
                self.assertEqual(code, 0, text)
                self.assertIn("  Total Lines of Code: 100\n", text)
                self.assertEqual(text.splitlines().count(self.ZEROED), 1)   # one line for two files
                with open(os.path.join(folder, "stats.svg"), encoding="utf-8") as handle:
                    self.assertNotIn("1 MB", handle.read())
                for word in ("huge", "vast", "inner", "main.go", "9876543", "1048577"):
                    self.assertNotIn(word, text)

    def test_the_line_about_1_mb_is_printed_only_when_a_file_was_counted_as_zero(self):
        large = 1024 * 1024 + 1
        for path, entry, lines in (
                ("counted.go", (50000, "Go", False, FILE), "50.1k"),     # GitHub did count it
                ("made.go", (None, "Go", True, FILE), "100"),            # these never count
                ("data.json", (None, "JSON", False, FILE), "100"),
                ("photo.png", (None, None, False, FILE), "100"),
                ("link.go", (None, "Go", False, LINK), "100"),
                ("vendor/x.go", (None, "Go", False, FILE), "100")):
            with self.subTest(path):
                fake = self.one_repository({"main.go": (100, "Go", False, FILE), path: entry},
                                           sizes={path: large})
                code, text, _ = run(fake)
                self.assertEqual(code, 0, text)
                self.assertIn("  Total Lines of Code: %s\n" % lines, text)
                self.assertNotIn("1 MB", text)
        _, text, _ = run(standard())
        self.assertNotIn("1 MB", text)

    def test_an_empty_file_counts_nothing_and_stops_nothing(self):
        fake = self.one_repository({"main.go": (100, "Go", False, FILE),
                                    "empty.go": (0, "Go", False, FILE)}, sizes={"empty.go": 0})
        code, text, _ = run(fake)
        self.assertEqual(code, 0, text)
        self.assertIn("  Total Lines of Code: 100\n", text)
        self.assertNotIn("1 MB", text)

    def test_fork_and_repository_without_languages_get_no_new_request(self):
        fake = standard()
        # the empty repository, now with a commit but still without languages
        fake.put("/repos/%s/empty-secret/commits" % O, {"per_page": 100},
                 [{"sha": "e" * 40, "author": None, "commit": {}}])
        lines_of(fake)
        trees = [key for _, key in fake.log if "/git/" in key]
        self.assertEqual(trees, ["/repos/%s/alpha-secret/git/trees/%s?recursive=1" % (O, HEAD_A),
                                 "/repos/%s/%s/git/trees/%s?recursive=1" % (L, L, HEAD_P)])
        self.assertEqual({given["name"] for given in fake.asked}, {"alpha-secret", L})

    def test_a_repository_without_commits_counts_nothing(self):
        fake = standard()
        fake.put("/repos/%s/empty-secret/languages" % O, None, {"Go": 1})    # commits answer 409
        self.assertEqual(lines_of(fake), "140")
        self.assertFalse([key for _, key in fake.log if "empty-secret/git/" in key])

    def test_folders_share_requests_until_one_is_full(self):
        def folder(name, size):
            return {"%s/%d.go" % (name, i): (1, "Go", False, FILE) for i in range(size)}
        # 60 + 40 fit one request, 30 opens the next, and 250 has one of its own
        files = {}
        for name, size in (("a", 60), ("b", 40), ("c", 30), ("d", 250), ("e", 1)):
            files.update(folder(name, size))
        fake = self.one_repository(files)
        self.assertEqual(lines_of(fake), "381")
        folders = [[expression for key, expression in given.items() if key.startswith("f")]
                   for given in fake.asked]
        self.assertEqual(folders, [["%s:%s" % (HEAD_A, name) for name in names]
                                   for names in (["a", "b"], ["c"], ["d"], ["e"])])

    def test_a_small_repository_adds_two_requests(self):
        def requests(fake):
            _, text, _ = run(fake)
            return int(text.split("with ")[1].split(" requests")[0])
        fake = standard()
        with_lines = requests(fake)
        self.assertEqual(with_lines, len(fake.log))
        original, pc.read_lines = pc.read_lines, lambda *given: (0, False)
        try:
            without = requests(standard())
        finally:
            pc.read_lines = original
        self.assertEqual(with_lines - without, 4)          # two repositories

    def test_requests_go_to_githubs_api_and_ask_for_no_contents(self):
        fake = standard()
        original, sent = fake.send, []

        def send(method, url, body):
            sent.append((method, url, body))
            return original(method, url, body)
        fake.send = send
        lines_of(fake)
        new = [(method, url, body) for method, url, body in sent
               if "/git/" in url or (body and b"lineCount" in body)]
        self.assertEqual(len(new), 4)
        for method, url, body in new:
            parts = urllib.parse.urlsplit(url)
            self.assertEqual((parts.scheme, parts.netloc), ("https", "api.github.com"))
            if body is None:
                self.assertRegex(parts.path, r"^/repos/[^/]+/[^/]+/git/trees/[0-9a-f]{40}$")
            else:
                self.assertEqual((method, parts.path), ("POST", "/graphql"))
                asked = json.loads(body)["query"]
                self.assertIn("{ entries { name lineCount isGenerated language { name } } }", asked)
                for word in ("text", "Blob", "object {", "oid", "path"):
                    self.assertNotIn(word, asked)
        for _, url, _ in sent:
            for word in ("/contents", "/blobs", "/tarball", "/zipball", "/readme", "/compare"):
                self.assertNotIn(word, url)

    def test_these_requests_go_through_the_sender_with_the_host_check(self):
        fake, hosts = standard(), []

        def urlopen(request, timeout):
            hosts.append(request.host)
            status, headers, text = fake.send(request.method, request.full_url, request.data)
            answer = io.BytesIO(text.encode())
            answer.status, answer.headers = status, headers
            if status != 200:
                raise urllib.error.HTTPError(request.full_url, status, "", headers, answer)
            return answer
        original, urllib.request.urlopen = urllib.request.urlopen, urlopen
        try:
            stats, _ = pc.gather(pc.GitHub("t0ken"), L, O, True, NOW)
            self.assertEqual(stats["lines"], 140)
            self.assertEqual(set(hosts), {"api.github.com"})
            self.assertEqual(len(fake.asked), 2)
            asked = len(hosts)
            for path in ("/graphql", "/repos/o/r/git/trees/x?recursive=1"):
                with self.assertRaises(pc.Stop):
                    pc.GitHub("t0ken").call("GET", "https://api.github.com.example" + path, "x")
            self.assertEqual(len(hosts), asked, "a refused request must not be sent")
        finally:
            urllib.request.urlopen = original

    def test_log_and_cards_hold_the_total_alone(self):
        fake = standard()
        code, text, folder = run(fake)
        self.assertEqual(code, 0, text)
        shown = text
        for name in ("stats.svg", "top-langs.svg"):
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                shown += handle.read()
        for word in PRIVATE_WORDS:
            self.assertNotIn(word, shown)
        # the lines of one repository (130, 10) or of one language (123, 11)
        self.assertNotRegex(text.split("\n", 1)[1], r"\b(130|10|123|11)\b")
        self.assertEqual([line.split(":")[0].strip() for line in text.splitlines()], [
            "Every figure was read, with %d requests." % len(fake.log),
            "Total Stars Earned", "Total Contributions", "Total Commits", "Total Lines of Code",
            "Total PRs", "Total PRs Merged", "Merged PRs Percentage", "Total PRs Reviewed",
            "Total Issues", "Total Discussions Started", "Total Discussions Answered",
            "PRs Commented", "PRs Reviewed", "Issues Commented", "Contributed to (last year)",
            "Contributed to (all time)", "Rank", "Languages",
            "Wrote %s and %s." % (os.path.join(folder, "stats.svg"),
                                  os.path.join(folder, "top-langs.svg"))])


    def test_the_guard_leaves_alone_what_counts_as_zero_lines(self):
        for path, count, size in (("huge.go", None, 1024 * 1024 + 1), ("huge.go", 0, 9876543),
                                  ("empty.go", 0, 0)):
            with self.subTest((path, count)):
                fake = self.one_repository({path: (count, "Go", False, FILE)}, sizes={path: size})
                code, text, _ = run(fake)
                self.assertEqual(code, 0, text)
                self.assertIn("  Total Lines of Code: 0\n", text)
                self.assertEqual(self.ZEROED in text, size > 1024 * 1024)

    def test_the_guard_leaves_alone_a_repository_that_is_not_asked_for_lines(self):
        fake = standard()
        # a fork with languages and commits, one without languages, one without commits
        beta, empty = "/repos/%s/beta-fork" % O, "/repos/%s/empty-secret" % O
        commit = [{"sha": "e" * 40, "author": None, "commit": {}}]
        fake.put(beta + "/languages", None, {"Go": 1})
        fake.put(beta + "/commits", {"per_page": 100}, commit)
        fake.put(empty + "/languages", None, {"Go": 1})        # its commits answer 409
        self.assertEqual(lines_of(fake), "140")
        fake.put(empty + "/languages", None, {})
        fake.put(empty + "/commits", {"per_page": 100}, commit)
        self.assertEqual(lines_of(fake), "140")
        self.assertFalse([key for _, key in fake.log
                          if key.startswith((beta + "/git/", empty + "/git/"))])

    def test_no_figure_of_one_repository_is_printed_by_any_way(self):
        # what is printed past `out` ends up in the run's log as well
        fake = standard()
        fake.hold(O + "/alpha-secret", {"main.go": (7654, "Go", False, FILE)}, HEAD_A)
        fake.hold(L + "/" + L, {"tool.sh": (3210, "Shell", False, FILE)}, HEAD_P)
        for code, spoil in ((0, lambda data: data), (1, lambda data: {"repository": None})):
            with self.subTest(code):
                fake.spoil, past = spoil, io.StringIO()
                with contextlib.redirect_stdout(past), contextlib.redirect_stderr(past):
                    ended, text, folder = run(fake)
                self.assertEqual(ended, code, text)
                self.assertEqual(past.getvalue(), "")
                shown = text
                for name in os.listdir(folder):
                    with open(os.path.join(folder, name), encoding="utf-8") as handle:
                        shown += handle.read()
                for figure in ("7654", "7,654", "7.7k", "3210", "3,210", "3.2k"):
                    self.assertNotIn(figure, shown)
                self.assertEqual("  Total Lines of Code: 10.9k\n" in text, code == 0)


class Refusing(unittest.TestCase):
    def assert_stopped(self, fake, needle, env=None):
        folder = tempfile.mkdtemp()
        code, text, _ = run(fake, env=env, folder=folder)
        self.assertEqual(code, 1, text)
        self.assertIn(needle, text)
        self.assertEqual(os.listdir(folder), [], "nothing may be written")
        for name in ("alpha-secret", "empty-secret", "beta-fork"):
            self.assertNotIn(name, text)
        return text

    def test_no_private_repository(self):
        fake = standard()
        fake.put("/orgs/%s/repos" % O, {"type": "all", "sort": "full_name", "per_page": 100},
                 [repo(O + "/beta-fork", fork=True, has_issues=False)])
        self.assert_stopped(fake, "no private repository")

    def test_private_check_can_be_switched_off(self):
        fake = standard()
        fake.put("/orgs/%s/repos" % O, {"type": "all", "sort": "full_name", "per_page": 100},
                 [repo(O + "/beta-fork", fork=True, has_issues=False)])
        code, text, _ = run(fake, env={"STATS_EXPECT_PRIVATE": "0"})
        self.assertEqual(code, 0, text)

    def test_missing_token(self):
        self.assert_stopped(standard(), "STATS_TOKEN is empty", env={"STATS_TOKEN": " "})

    def test_bad_names(self):
        self.assert_stopped(standard(), "STATS_LOGIN is not", env={"STATS_LOGIN": "a b"})
        self.assert_stopped(standard(), "STATS_ORG is not", env={"STATS_ORG": "x/../y"})

    def test_private_repository_fails_without_its_name(self):
        fake = standard()
        del fake.table["/repos/%s/alpha-secret/languages" % O]
        text = self.assert_stopped(fake, "organization repository 1 (private, alphabetical order)")
        self.assertIn("404", text)
        self.assertIn("Not Found", text)

    def test_incomplete_search(self):
        fake = standard()
        key = ("/search/issues", "commenter:%s -author:%s type:issue -user:%s -org:%s" % (L, L, L, O))
        fake.search[key] = (7, [], True)
        self.assert_stopped(fake, "incomplete")

    def test_a_repository_elsewhere_that_cannot_be_searched_counts_no_commits(self):
        fake = standard()
        del fake.search[("/search/commits", "author:%s repo:x/one" % L)]     # answers 422
        code, text, _ = run(fake)
        self.assertEqual(code, 0, text)
        self.assertIn("Total Commits: 63", text)
        self.assertIn("Contributed to (last year): 2", text)

    def test_commit_search_is_only_made_per_repository(self):
        fake = standard()
        run(fake)
        asked = [urllib.parse.parse_qs(urllib.parse.urlsplit(k).query) for _, k in fake.log
                 if k.startswith("/search/commits")]
        self.assertEqual(len(asked), 3)
        for q in asked:
            self.assertIn(" repo:", q["q"][0])
            self.assertEqual((q["sort"], q["order"], q["per_page"]), (["author-date"], ["desc"], ["1"]))

    def test_commits_are_never_filtered_by_author_in_the_request(self):
        fake = standard()
        run(fake)
        self.assertFalse([k for _, k in fake.log if "/commits?" in k and "author=" in k])


    def test_graphql_errors(self):
        fake = standard()
        original = fake.send

        def send(method, url, body):
            if url.endswith("/graphql"):
                return 200, {}, json.dumps({"errors": [{"type": "FORBIDDEN", "message": "x"}]})
            return original(method, url, body)
        fake.send = send
        self.assert_stopped(fake, "GraphQL answer for the account's profile held errors (FORBIDDEN)")

    def test_bad_credentials(self):
        fake = standard()
        fake.send = lambda m, u, b: (401, {}, json.dumps({"message": "Bad credentials"}))
        self.assert_stopped(fake, 'GitHub answered 401 for the account\'s profile ("Bad credentials")')

    def test_unknown_reason_is_not_echoed(self):
        fake = standard()
        key = "/repos/%s/alpha-secret/languages" % O
        fake.table[key] = (403, {}, json.dumps({"message": "alpha-secret is secret"}))
        text = self.assert_stopped(fake, "GitHub answered 403")
        self.assertNotIn("is secret", text)

    def test_unexpected_error_hides_its_message(self):
        fake = standard()
        fake.graphql_user = {"name": "alpha-secret"}          # missing keys: KeyError inside
        self.assert_stopped(fake, "an unexpected KeyError at line")

    TREE = "/repos/%s/alpha-secret/git/trees/%s?recursive=1" % (O, HEAD_A)
    LABEL = "organization repository 1 (private, alphabetical order)"

    def assert_lines_stop(self, fake, needle):
        text = self.assert_stopped(fake, needle)
        self.assertEqual(len(text.splitlines()), 1, text)
        for word in PRIVATE_WORDS:
            self.assertNotIn(word, text)
        return text

    def test_a_list_of_files_that_cannot_be_read(self):
        for status in (403, 404, 409, 500):
            with self.subTest(status):
                fake = standard()
                fake.table[self.TREE] = (status, {}, json.dumps({"message": "main.go is secret"}))
                self.assert_lines_stop(
                    fake, "GitHub answered %d for the list of files of %s" % (status, self.LABEL))

    def test_a_list_of_files_that_is_cut_short(self):
        fake = standard()
        status, headers, body = fake.table[self.TREE]
        fake.table[self.TREE] = (status, headers, json.dumps(dict(json.loads(body), truncated=True)))
        text = self.assert_lines_stop(fake, "GitHub cut a repository's list of files short")
        self.assertNotIn("alphabetical order", text)       # not even its place in the list

    def test_a_list_of_files_without_its_truncated_mark(self):
        for mark in ({}, {"truncated": None}, {"truncated": "false"}):
            with self.subTest(mark):
                fake = standard()
                status, headers, body = fake.table[self.TREE]
                listing = json.loads(body)
                del listing["truncated"]
                fake.table[self.TREE] = (status, headers, json.dumps(dict(listing, **mark)))
                self.assert_lines_stop(fake, "GitHub cut a repository's list of files short")

    def test_a_list_of_files_that_is_no_list(self):
        for body in ("[]", "{}", "null", '{"tree": null, "truncated": false}'):
            with self.subTest(body):
                fake = standard()
                fake.table[self.TREE] = (200, {}, body)
                self.assert_lines_stop(fake, "the list of files of %s was not a list" % self.LABEL)

    def answer_line_counts_with(self, *answer):
        fake = standard()
        original = fake.send

        def send(method, url, body):
            if body and b"lineCount" in body:
                fake.log.append((method, "line counts"))
                return answer
            return original(method, url, body)
        fake.send = send
        return fake

    def test_line_counts_that_take_too_long(self):
        for status in (0, 502, 504):
            with self.subTest(status):
                fake = self.answer_line_counts_with(status, {}, "main.go took too long")
                self.assert_lines_stop(fake, "for the line counts of a repository.")
                self.assertEqual(fake.log.count(("POST", "line counts")), 4)

    def test_line_counts_with_errors(self):
        # GitHub sends what it has along with the error when a query costs too much
        fake = self.answer_line_counts_with(200, {}, json.dumps(
            {"data": {"repository": {"f0": {"entries": []}}},
             "errors": [{"type": "RESOURCE_LIMITS_EXCEEDED", "message": "at main.go"}]}))
        self.assert_lines_stop(
            fake, "the line counts of a repository held errors (RESOURCE_LIMITS_EXCEEDED)")

    def test_line_counts_that_are_cut_short(self):
        def no_repository(data):
            return {"repository": None}

        def no_folder(data):
            data["repository"]["f0"] = None
            return data

        def no_entries(data):
            data["repository"]["f0"] = {"entries": None}
            return data

        def empty_entry(data):
            data["repository"]["f0"]["entries"][0] = None
            return data

        def one_missing(data):
            del data["repository"]["f1"]["entries"][0]
            return data
        for spoil in (no_repository, no_folder, no_entries, empty_entry, one_missing):
            with self.subTest(spoil.__name__):
                fake = standard()
                fake.spoil = spoil
                self.assert_lines_stop(fake, "GitHub cut a repository's line counts short")

    def test_a_counted_file_without_a_line_count(self):
        for size in (1000, 1024 * 1024, None):      # up to 1 MB, and of a size not given
            with self.subTest(size):
                fake = standard()
                fake.sizes = {"inner/worker.go": size}
                fake.hold(O + "/alpha-secret",
                          dict(LINES_A, **{"inner/worker.go": (None, "Go", False, FILE)}), HEAD_A)
                self.assert_lines_stop(fake, "GitHub gave no line count for a file of " + self.LABEL)

    def test_a_large_file_does_not_hide_a_smaller_one_without_a_line_count(self):
        fake = standard()
        fake.sizes = {"main.go": 5000000}
        fake.hold(O + "/alpha-secret", dict(LINES_A, **{
            "main.go": (None, "Go", False, FILE), "inner/worker.go": (None, "Go", False, FILE)}), HEAD_A)
        text = self.assert_lines_stop(fake, "GitHub gave no line count for a file of " + self.LABEL)
        self.assertNotIn("1 MB", text)

    def test_an_unexpected_answer_about_a_file_hides_its_name(self):
        def no_mark(data):
            for folder in data["repository"].values():
                for entry in folder["entries"]:
                    del entry["isGenerated"]
            return data

        def odd_language(data):
            for folder in data["repository"].values():
                for entry in folder["entries"]:
                    entry["language"] = entry["name"]
            return data
        for spoil, kind in ((no_mark, "KeyError"), (odd_language, "AttributeError")):
            with self.subTest(kind):
                fake = standard()
                fake.spoil = spoil
                self.assert_lines_stop(fake, "an unexpected %s at line" % kind)

    GUARD = "GitHub names a language for %s, but no file there was counted"

    def test_a_repository_with_languages_and_no_counted_file(self):
        def no_language(entry):
            entry["language"] = None

        def another_name(entry):
            if entry["language"]:
                entry["language"]["name"] = entry["language"]["name"].lower()

        def generated(entry):
            entry["isGenerated"] = True
        for change in (no_language, another_name, generated):
            with self.subTest(change.__name__):
                def spoil(data, change=change):
                    for folder in data["repository"].values():
                        for entry in folder["entries"]:
                            change(entry)
                    return data
                fake = standard()
                fake.spoil = spoil
                self.assert_lines_stop(fake, self.GUARD % self.LABEL)
        for name, files in (
                ("no files", {}),
                ("other language", {"x.py": (77, "Python", False, FILE)}),
                ("borrowed", {"vendor/x.go": (77, "Go", False, FILE)}),
                ("no files of its own", {"x.go": (77, "Go", False, LINK),
                                         "y.go": (77, "Go", False, SUBMODULE)})):
            with self.subTest(name):
                fake = standard()
                fake.hold(O + "/alpha-secret", files, HEAD_A)
                self.assert_lines_stop(fake, self.GUARD % self.LABEL)

    def test_a_later_repository_with_no_counted_file(self):
        # the lines of the repositories before it do not hide it
        fake = standard()
        fake.hold(L + "/" + L, {"notes.md": (77, "Markdown", False, FILE)}, HEAD_P)
        text = self.assert_lines_stop(
            fake, self.GUARD % "personal repository 1 (public, alphabetical order)")
        self.assertNotIn("130", text)

    def test_errors_hold_no_line_figure(self):
        # each line in full, so that nothing can be added to it unnoticed
        def missing_count(fake):
            fake.hold(O + "/alpha-secret",
                      dict(LINES_A, **{"inner/worker.go": (None, "Go", False, FILE)}), HEAD_A)

        def missing_file(fake):
            def spoil(data):
                del data["repository"]["f1"]["entries"][0]
                return data
            fake.spoil = spoil

        def cut_list(fake):
            status, headers, body = fake.table[self.TREE]
            fake.table[self.TREE] = (status, headers,
                                     json.dumps(dict(json.loads(body), truncated=True)))

        def no_counted_file(fake):
            fake.hold(L + "/" + L, {}, HEAD_P)

        def refused(fake):
            fake.table["/repos/%s/%s/git/trees/%s?recursive=1" % (L, L, HEAD_P)] = (
                404, {}, json.dumps({"message": "Not Found"}))
        personal = "personal repository 1 (public, alphabetical order)"
        for spoil, line in (
                (missing_count, "GitHub gave no line count for a file of " + self.LABEL),
                (missing_file, "GitHub cut a repository's line counts short"),
                (cut_list, "GitHub cut a repository's list of files short"),
                (no_counted_file, self.GUARD % personal),
                (refused, 'GitHub answered 404 for the list of files of %s ("Not Found")' % personal)):
            with self.subTest(spoil.__name__):
                fake = standard()
                spoil(fake)
                self.assertEqual(self.assert_stopped(fake, ""), "Stopped: %s.\n" % line)

    def test_an_unknown_kind_of_graphql_error_is_not_printed(self):
        what = "GitHub's GraphQL answer for the line counts of %s held errors" % self.LABEL
        for kinds, shown in (
                (["inner/worker.go"], ""), (["SOMETHING_NEW"], ""), (["FORBIDDEN: main.go"], ""),
                ([None], ""), ([["FORBIDDEN"]], ""), ([{"main.go": 1}], ""),
                (["NOT_FOUND", "main.go", "FORBIDDEN", "NOT_FOUND"], " (FORBIDDEN, NOT_FOUND)")):
            with self.subTest(kinds):
                fake = self.answer_line_counts_with(200, {}, json.dumps(
                    {"data": None, "errors": [{"type": kind, "message": "m"} for kind in kinds]}))
                self.assertEqual(self.assert_lines_stop(fake, what),
                                 "Stopped: %s%s.\n" % (what, shown))
        fake = self.answer_line_counts_with(200, {}, '{"data": null, "errors": [{"message": "m"}]}')
        self.assertEqual(self.assert_lines_stop(fake, what), "Stopped: %s.\n" % what)

    # The errors that would tell how large one repository is do not say which
    # one it was. Each line in full, so that nothing can be added to it unnoticed.

    def test_cut_line_counts_hold_no_place(self):
        for name in ("alpha-secret", L):       # the organization's and the account's own
            with self.subTest(name):
                fake = standard()
                fake.spoil = lambda data: (
                    {"repository": None} if fake.asked[-1]["name"] == name else data)
                self.assertEqual(self.assert_lines_stop(fake, ""),
                                 "Stopped: GitHub cut a repository's line counts short.\n")

    def graphql_errors_line(self, kinds):
        """The log's line when the line counts come back with errors of these kinds."""
        return self.assert_lines_stop(self.answer_line_counts_with(200, {}, json.dumps(
            {"data": None, "errors": [{"type": kind, "message": "m"} for kind in kinds]
             or [{"message": "m"}]})), "")

    LARGE = ("MAX_NODE_LIMIT_EXCEEDED", "RESOURCE_LIMITS_EXCEEDED")
    NOT_LARGE = ("FORBIDDEN", "INSUFFICIENT_SCOPES", "NOT_FOUND", "RATE_LIMIT", "RATE_LIMITED")

    def test_a_graphql_error_about_too_large_a_question_holds_no_place(self):
        line = ("Stopped: GitHub's GraphQL answer for the line counts of a repository "
                "held errors (%s).\n")
        for large in self.LARGE:
            for beside in ((),) + tuple((kind,) for kind in self.NOT_LARGE):
                with self.subTest((large, beside)):
                    shown = line % ", ".join(sorted((large,) + beside))
                    self.assertEqual(self.graphql_errors_line((large,) + beside), shown)
                    self.assertEqual(self.graphql_errors_line(beside + (large,)), shown)
            for unknown in ("SOMETHING_NEW", None):
                with self.subTest((large, unknown)):
                    self.assertEqual(self.graphql_errors_line((unknown, large)), line % large)
        self.assertEqual(self.graphql_errors_line(self.LARGE), line % ", ".join(self.LARGE))

    def test_any_other_graphql_error_holds_the_place(self):
        line = "Stopped: GitHub's GraphQL answer for the line counts of %s held errors%s.\n"
        for kind in self.NOT_LARGE:
            with self.subTest(kind):
                self.assertEqual(self.graphql_errors_line((kind,)),
                                 line % (self.LABEL, " (%s)" % kind))
        for kinds in ((), ("SOMETHING_NEW",)):
            with self.subTest(kinds):
                self.assertEqual(self.graphql_errors_line(kinds), line % (self.LABEL, ""))

    def test_too_many_pages(self):
        alpha, own = "/repos/%s/alpha-secret" % O, "/repos/%s/%s" % (L, L)
        for path, what in (
                (alpha + "/commits", "the commits in a repository"),
                (own + "/commits", "the commits in a repository"),
                (alpha + "/pulls", "the pull requests of a repository"),
                (alpha + "/issues", "the issues of a repository"),
                (alpha + "/issues/comments", "the comments in a repository"),
                (alpha + "/pulls/comments", "the review comments in a repository"),
                (alpha + "/pulls/9/reviews", "the reviews of a pull request in a repository"),
                # these two are not one repository's
                ("/orgs/%s/repos" % O, "the organization's list of repositories"),
                ("/users/%s/repos" % L, "the account's list of public repositories")):
            with self.subTest(path):
                fake = standard()
                original = fake.send

                def send(method, url, body):
                    status, headers, text = original(method, url, body)
                    if urllib.parse.urlsplit(url).path == path:      # every page has a next one
                        headers = {"link": '<%s>; rel="next"' % url}
                    return status, headers, text
                fake.send = send
                self.assertEqual(self.assert_stopped(fake, ""),
                                 "Stopped: too many pages for %s.\n" % what)
                self.assertEqual(len([key for _, key in fake.log
                                      if urllib.parse.urlsplit(key).path == path]), 200)

    def test_line_counts_that_take_too_long_hold_no_place(self):
        for status, shown in ((0, "no connection"), (502, "502"), (504, "504")):
            with self.subTest(status):
                fake = self.answer_line_counts_with(status, {}, "")
                self.assertEqual(
                    self.assert_lines_stop(fake, ""),
                    "Stopped: GitHub answered %s for the line counts of a repository.\n" % shown)

    def test_any_other_status_for_line_counts_holds_the_place(self):
        for status in (401, 403, 404, 429, 500, 503):
            with self.subTest(status):
                fake = self.answer_line_counts_with(status, {}, "")
                self.assertEqual(self.assert_lines_stop(fake, ""),
                                 "Stopped: GitHub answered %d for the line counts of %s.\n"
                                 % (status, self.LABEL))

    def test_any_other_request_that_takes_too_long_holds_the_place(self):
        alpha = "/repos/%s/alpha-secret" % O
        for key, what in ((self.TREE, "the list of files of "),
                          (alpha + "/languages", "the languages of "),
                          (alpha + "/commits?per_page=100", "the commits in ")):
            for status, shown in ((0, "no connection"), (502, "502"), (504, "504")):
                with self.subTest((key, status)):
                    fake = standard()
                    fake.table[key] = (status, {}, "")
                    self.assertEqual(
                        self.assert_lines_stop(fake, ""),
                        "Stopped: GitHub answered %s for %s.\n" % (shown, what + self.LABEL))

    def test_no_languages(self):
        fake = standard()
        fake.put("/repos/%s/alpha-secret/languages" % O, None, {})
        fake.put("/repos/%s/%s/languages" % (L, L), None, {})
        self.assert_stopped(fake, "no language figures")

    def test_empty_repository_is_not_an_error(self):
        fake = standard()
        code, text, _ = run(fake)
        self.assertEqual(code, 0, text)
        self.assertTrue([k for _, k in fake.log if "empty-secret/commits" in k])


class Transport(unittest.TestCase):
    def test_retries_then_succeeds(self):
        fake = standard()
        key = "/repos/%s/alpha-secret/languages" % O
        fake.fail_once[key] = (502, {}, "")
        code, text, _ = run(fake)
        self.assertEqual(code, 0, text)
        self.assertIn(("SLEEP", 5), fake.log)

    def test_retry_after(self):
        fake = standard()
        key = "/search/issues?" + urllib.parse.urlencode(
            {"q": "author:%s type:pr is:merged -user:%s -org:%s" % (L, L, O),
             "per_page": 1, "page": 1})
        fake.fail_once[key] = (403, {"retry-after": "30"},
                               json.dumps({"message": "You have exceeded a secondary rate limit"}))
        code, text, _ = run(fake)
        self.assertEqual(code, 0, text)
        self.assertIn(("SLEEP", 31), fake.log)

    def test_gives_up_after_four_tries(self):
        fake = standard()
        fake.send = lambda m, u, b: (503, {}, "")
        folder = tempfile.mkdtemp()
        code, text, _ = run(fake, folder=folder)
        self.assertEqual(code, 1)
        self.assertIn("GitHub answered 503", text)

    def test_plain_403_is_not_retried(self):
        fake = standard()
        calls = []

        def send(method, url, body):
            calls.append(url)
            return 403, {}, json.dumps(
                {"message": "Resource protected by organization SAML enforcement. More"})
        fake.send = send
        code, text, _ = run(fake)
        self.assertEqual(code, 1)
        self.assertEqual(len(calls), 1)
        self.assertIn("SAML enforcement", text)

    def test_link_on_another_host_is_refused(self):
        with self.assertRaises(pc.Stop):
            pc._link({"link": '<https://evil.example/x?page=2>; rel="next"'}, "next")

    def test_real_sender_refuses_other_hosts(self):
        gh = pc.GitHub("t")
        with self.assertRaises(pc.Stop):
            gh._send_over_https("GET", "https://example.com/x", None)

    REFUSED = "Stopped: refused a redirect to an address outside https://api.github.com.\n"

    @contextlib.contextmanager
    def under_urllib(self, fake, redirects):
        """Python's own urllib over a stand-in for the connection, which answers
        with a redirect at the paths named in `redirects`, as {path: (status,
        address)}. Gives the list of what was sent, as (address, headers)."""
        sent = []

        def connection(handler, request, timeout=None):
            sent.append((request.full_url, dict(request.header_items())))
            path = request.full_url[len(API):]
            if not request.full_url.startswith(API + "/"):
                status, headers, text = 200, {}, "{}"
            elif path in redirects:
                status, headers, text = redirects[path][0], {"Location": redirects[path][1]}, ""
            else:
                status, headers, text = fake.send(
                    request.get_method(), request.full_url, request.data)
            message = email.message.Message()
            for name, value in headers.items():
                message[name] = value
            answer = urllib.response.addinfourl(
                io.BytesIO(text.encode()), message, request.full_url, status)
            answer.msg = ""
            return answer
        with mock.patch.object(urllib.request.HTTPSHandler, "https_open", connection), \
                mock.patch.object(urllib.request.HTTPHandler, "http_open", connection), \
                mock.patch.object(urllib.request.FTPHandler, "ftp_open", connection):
            yield sent

    def run_over_urllib(self, redirects):
        folder, text = tempfile.mkdtemp(), io.StringIO()
        with self.under_urllib(standard(), redirects) as sent:
            code = pc.main(environ={"STATS_TOKEN": "t0ken", "STATS_LOGIN": L, "STATS_ORG": O,
                                    "STATS_OUT": folder}, now=NOW, out=text)
        return code, text.getvalue(), folder, sent

    LANGUAGES = "/repos/%s/alpha-secret/languages" % O

    def assert_not_followed(self, redirects, line):
        code, text, folder, sent = self.run_over_urllib(redirects)
        self.assertEqual((code, text), (1, line))
        self.assertEqual(os.listdir(folder), [], "nothing may be written")
        self.assertTrue(sent)
        for address, _ in sent:
            self.assertTrue(address.startswith("https://api.github.com/"), address)
        # the last thing sent is the request that was answered with the redirect
        self.assertEqual(sent[-1][0], API + list(redirects)[-1])

    def test_a_redirect_to_another_host_stops_the_run(self):
        for status in (301, 302, 303, 307, 308):
            for address in ("https://elsewhere.example/alpha-secret", "//elsewhere.example/x",
                            "https://api.github.com.example/x", "https://api.github.com@x.example/",
                            "https://github.com/x", "http://api.github.com/x", "ftp://x.example/x"):
                with self.subTest((status, address)):
                    self.assert_not_followed({self.LANGUAGES: (status, address)}, self.REFUSED)

    def test_a_redirect_to_another_port_stops_the_run(self):
        for status in (301, 302, 303, 307, 308):
            with self.subTest(status):
                self.assert_not_followed(
                    {self.LANGUAGES: (status, "https://api.github.com:8443/x")}, self.REFUSED)

    def test_a_redirect_of_a_graphql_request_to_another_host_stops_the_run(self):
        for status in (301, 302, 303, 307, 308):
            with self.subTest(status):
                self.assert_not_followed(
                    {"/graphql": (status, "https://elsewhere.example/graphql")}, self.REFUSED)

    def test_a_second_redirect_is_checked_like_the_first(self):
        self.assert_not_followed(
            {self.LANGUAGES: (301, API + "/repositories/7/languages"),
             "/repositories/7/languages": (302, "https://elsewhere.example/x")}, self.REFUSED)

    def test_a_redirect_to_what_is_no_web_address_stops_the_run(self):
        # Python itself refuses these, so they end as any other status does
        for address in ("file:///etc/hostname", "data:,x"):
            with self.subTest(address):
                self.assert_not_followed(
                    {self.LANGUAGES: (302, address)}, "Stopped: GitHub answered 302 for the "
                    "languages of organization repository 1 (private, alphabetical order).\n")

    def test_a_redirect_within_the_api_is_followed(self):
        code, plain, _, before = self.run_over_urllib({})
        self.assertEqual(code, 0, plain)
        for status in (301, 302, 307):
            for address in (API + "/repos/%s/%s/languages" % (L, L),
                            "/repos/%s/%s/languages" % (L, L)):
                with self.subTest((status, address)):
                    code, text, _, sent = self.run_over_urllib({self.LANGUAGES: (status, address)})
                    self.assertEqual(code, 0, text)
                    self.assertEqual(len(sent), len(before) + 1)
                    self.assertIn("Total Lines of Code: 140", text)
                    self.assertEqual({headers["Authorization"] for _, headers in sent},
                                     {"Bearer t0ken"})

    def test_search_pages_through_items(self):
        fake = Fake()
        items = [{"repository_url": API + "/repos/o/r%d" % i, "created_at": None}
                 for i in range(250)]
        fake.search[("/search/issues", "q1")] = (250, items, False)
        gh = pc.GitHub("t", send=fake.send)
        total, found = gh.search("issues", "q1", "x", items=True)
        self.assertEqual((total, len(found)), (250, 250))
        self.assertEqual(len([1 for m, k in fake.log if k.startswith("/search/")]), 3)

    def test_search_stops_at_the_limit(self):
        fake = Fake()
        items = [{"n": i} for i in range(1000)]
        fake.search[("/search/issues", "q2")] = (4321, items, False)
        gh = pc.GitHub("t", send=fake.send)
        total, found = gh.search("issues", "q2", "x", items=True)
        self.assertEqual((total, len(found)), (4321, 1000))


class Drawing(unittest.TestCase):
    STATS = {"stars": 0, "contributions": 163, "commits": 124, "lines": 4321, "prs": 34, "merged": 25,
             "reviews": 0, "issues": 8, "discussions_started": 0, "discussions_answered": 0,
             "prs_commented": 0, "prs_reviewed": 0, "issues_commented": 12,
             "contributed_recently": 3, "contributed": 11, "followers": 0,
             "name": "James <Stewart> & Co"}

    def test_rank_matches_the_old_card(self):
        # the old card's figures on 10 December, with the account's four followers
        old = dict(self.STATS, commits=120, prs=29, issues=8, followers=4)
        level, percentile = pc.rank_of(old)
        self.assertEqual(level, "C+")
        # the old card's ring stood at 217.034 of 251.327, which is 86.36 percent
        self.assertAlmostEqual(percentile, 217.0342523662811 / 251.32741228718345 * 100, places=6)

    def test_rank_levels(self):
        top = dict(self.STATS, commits=10 ** 6, prs=10 ** 5, issues=10 ** 5, reviews=10 ** 4,
                   stars=10 ** 7, followers=10 ** 7)
        self.assertEqual(pc.rank_of(top)[0], "S")
        zero = dict(self.STATS, commits=0, prs=0, issues=0)
        self.assertEqual(pc.rank_of(zero), ("C", 100.0))

    def test_card_is_well_formed_and_escaped(self):
        import xml.dom.minidom
        svg = pc.draw_stats_card(self.STATS)
        xml.dom.minidom.parseString(svg)
        self.assertIn("James &lt;Stewart&gt; &amp; Co&#x27;s GitHub Stats", svg)
        self.assertIn('height="470"', svg)
        self.assertEqual(svg.count('class="stat"'), 32)
        langs = pc.draw_languages_card({"Go": 880, "C#": 60, "<b>": 60})
        xml.dom.minidom.parseString(langs)
        self.assertIn("&lt;b&gt; 6.00%", langs)

    def test_one_language_and_six(self):
        import xml.dom.minidom
        xml.dom.minidom.parseString(pc.draw_languages_card({"Go": 1}))
        self.assertIn("Go 100.00%", pc.draw_languages_card({"Go": 1}))

    def test_short_numbers(self):
        self.assertEqual([pc.short(n) for n in (0, 999, 1000, 1049, 1050, 12345)],
                         ["0", "999", "1k", "1k", "1.1k", "12.3k"])

    def test_short_numbers_of_a_million_or_more(self):
        self.assertEqual([pc.short(n) for n in (999949, 1000000, 1049999, 1234567, 12345678)],
                         ["999.9k", "1M", "1M", "1.2M", "12.3M"])

    def test_lines_stand_under_commits_and_change_nothing_else(self):
        rows = pc.stats_rows(self.STATS)
        self.assertEqual(rows[2:5], [("commit", "Total Commits", "124"),
                                     ("lines", "Total Lines of Code", "4.3k"),
                                     ("pr", "Total PRs", "34")])
        self.assertEqual(len(rows), 16)
        self.assertEqual(len({pc.ICONS[icon] for icon in pc.ICONS}), len(pc.ICONS))
        self.assertEqual(pc.rank_of(self.STATS), pc.rank_of(dict(self.STATS, lines=10 ** 9)))

    def test_possessive(self):
        self.assertEqual(pc._possessive("James Stewart"), "James Stewart's")
        self.assertEqual(pc._possessive("Chris"), "Chris'")

    def test_same_figures_give_the_same_file(self):
        self.assertEqual(pc.draw_stats_card(self.STATS), pc.draw_stats_card(dict(self.STATS)))


if __name__ == "__main__":
    unittest.main(verbosity=1)
