"""Tests for scripts/profile_cards.py with a stand-in for GitHub.

They contact nothing: every request the script makes is answered from a table.
Keep this file in a tests/ folder next to scripts/ in the profile repository
and run it with:  python tests/test_cards.py
"""
import datetime as dt
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.parse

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

    def put(self, path, params, body, status=200, link=None):
        key = path + ("?" + urllib.parse.urlencode(params) if params else "")
        headers = {"link": link} if link else {}
        self.table[key] = (status, headers, json.dumps(body))

    def send(self, method, url, body):
        assert url.startswith(API + "/"), url
        key = url[len(API):]
        self.log.append((method, key))
        if key in self.fail_once:
            return self.fail_once.pop(key)
        if method == "POST" and key == "/graphql":
            query = json.loads(body)["query"]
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
    STATS = {"stars": 0, "contributions": 163, "commits": 124, "prs": 34, "merged": 25,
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
        self.assertIn('height="445"', svg)
        self.assertEqual(svg.count('class="stat"'), 30)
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

    def test_possessive(self):
        self.assertEqual(pc._possessive("James Stewart"), "James Stewart's")
        self.assertEqual(pc._possessive("Chris"), "Chris'")

    def test_same_figures_give_the_same_file(self):
        self.assertEqual(pc.draw_stats_card(self.STATS), pc.draw_stats_card(dict(self.STATS)))


if __name__ == "__main__":
    unittest.main(verbosity=1)
