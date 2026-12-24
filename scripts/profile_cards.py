#!/usr/bin/env python3
"""Draws the two cards on the profile page: GitHub stats and top languages.

It reads GitHub's API with a read-only token, counts repository by repository,
and writes profile/stats.svg and profile/top-langs.svg. It uses the Python
standard library only, and it sends requests to api.github.com and nowhere
else: a redirect to any other address is not followed and stops the run.
Nothing is written unless every figure was read: on any error it stops with
exit code 1 and leaves the last good cards in place.

Run by .github/workflows/update-cards.yml. Settings come from the environment:

  STATS_TOKEN           read-only token (required)
  STATS_LOGIN           the account the cards are about (required)
  STATS_ORG             organization whose repositories count as the
                        account's own work (optional)
  STATS_OUT             folder to write to (default: profile)
  STATS_EXPECT_PRIVATE  "1" (default) stops the run when the token shows no
                        private repository in STATS_ORG, which is what an
                        unapproved or expired token looks like. Set "0" for
                        an account with public repositories only.

Where each figure comes from:

  Own repositories (those of STATS_ORG, and the account's public ones) are
  read one at a time: stars, languages, commits by the account on the default
  branch, lines of code, pull requests, issues, comments and reviews. Commits
  are counted by listing every commit, so a repository with a very long
  history takes one request for each hundred commits. Forks are left out of
  the stars, languages, commit and line figures, as GitHub does on a profile.

  Total Lines of Code is the size of the code in the own repositories, as the
  files stand at the head of the default branch, whoever wrote them. It counts
  every line, blank lines and comments included, of each file whose language
  is among the ones GitHub's language figures name for that repository, or
  belongs to one of them as those figures have it, the way TSX belongs to
  TypeScript. Files that GitHub marks as generated, submodules and symbolic
  links count nothing, and neither does a folder of code brought in from
  elsewhere, such as vendor or node_modules: GitHub's language figures leave
  these out by name too, and VENDORED below says which ones are meant. What a
  repository's .gitattributes file says about such a folder is not seen,
  because no file is read. The line counts, languages and generated marks are
  GitHub's own, from its description of each folder. The script never asks for
  the contents of a file.

  A file over 1 MB (1,048,576 bytes) that would count, but for which GitHub
  gives no line count or a count of zero, counts as zero lines, and the run log
  then says that there was at least one. Without this, one such file would keep
  the cards from ever being drawn again. Any smaller file that would count but
  has no line count stops the run. So does a repository for which GitHub's
  language figures name a language but in which no file counts, because its
  lines would be missing from the total without a sign.

  Public repositories of other owners are covered by GitHub's search, with
  the own repositories excluded, so nothing is counted twice. Commits there
  are counted in each repository where the account opened a pull request or
  an issue, which is how GitHub counts them on a profile.

  Total Contributions, Total PRs Reviewed (the last year's reviews) and the
  two discussion figures are GitHub's own numbers for the account. Total
  Contributions includes private work only when "Include private
  contributions on my profile" is switched on in the account's settings.

  Contributed to counts repositories other than the account's personal ones
  that hold a commit, pull request or issue by the account.

The run log of a public repository is public. This script therefore never
prints a repository's name or how many repositories there are, and it names
a failing repository by its place in the alphabetical list instead. It leaves
out the place, too, where the error would tell that the repository is a large
one: when GitHub cuts its list of files or its line counts short; when a list
of its commits, pull requests, issues, comments or reviews has too many pages;
when a question about its line counts asks too much of GitHub, which is the
GraphQL error MAX_NODE_LIMIT_EXCEEDED or RESOURCE_LIMITS_EXCEEDED; and when
such a question may have taken too long, which ends in no connection or in the
status 502 or 504. It never prints the name of a file or folder, how many
there are, or any line figure but the total. Of what GitHub says about an
error it prints the status and words from fixed lists in this file, and
nothing else.

The rank formula is a port of calculateRank from github-readme-stats
(https://github.com/anuraghazra/github-readme-stats), MIT License, Copyright
(c) 2020 Anurag Hazra. The card layout follows that project's cards. The
icons are drawn here and are not taken from it.

Language colours, the list of language pairs (which language belongs to which)
and the list of folders that hold code brought in from elsewhere are the ones
GitHub Linguist publishes (https://github.com/github-linguist/linguist), MIT
License, Copyright (c) GitHub, Inc. The language pairs and the folders were
copied from its commit ebda35ed17a8c60935e25f0a9845507b1417e479, which is
release 9.8.2. Of its vendor list, only the entries that end with a slash were
copied.
"""

import datetime as dt
import html
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"
API_VERSION = "2022-11-28"
LANGS_SHOWN = 5
MAX_PAGES = 200          # a stop for runaway paging, far above any real need
SEARCH_LIMIT = 1000      # GitHub's search returns at most this many results
ENTRIES_PER_REQUEST = 100  # files and subfolders to ask line counts for at once
LARGE_FILE = 1024 * 1024   # bytes; Linguist does not split a larger file into lines

# The dark_github theme of the old cards.
TITLE_COLOR = "#4493f8"
ICON_COLOR = "#4493f8"
TEXT_COLOR = "#9198a1"
BG_COLOR = "#0d1117"
BORDER_COLOR = "#3d444d"
FONT = "'Segoe UI', Ubuntu, 'Helvetica Neue', Sans-Serif"

DEFAULT_LANG_COLOR = "#858585"
LANG_COLORS = {
    "Astro": "#ff5a03", "Batchfile": "#C1F12E", "C": "#555555",
    "C#": "#7355dd", "C++": "#f34b7d", "CMake": "#DA3434",
    "CSS": "#663399", "Dart": "#00B4AB", "Dockerfile": "#384d54",
    "Elixir": "#8847B9", "Go": "#00ADD8", "Go Template": "#00ADD8",
    "Groovy": "#4298b8", "HCL": "#844FBA", "HTML": "#e34c26",
    "Handlebars": "#f7931e", "Haskell": "#5e5086", "Java": "#b07219",
    "JavaScript": "#f1e05a", "Jinja": "#a52a22", "Jupyter Notebook": "#DA5B0B",
    "Just": "#384d54", "Kotlin": "#A97BFF", "Less": "#1d365d",
    "Lua": "#000080", "MDX": "#fcb32c", "Makefile": "#427819",
    "Nix": "#7e7eff", "Objective-C": "#438eff", "PHP": "#4F5D95",
    "PLpgSQL": "#336790", "Perl": "#0298c3", "PowerShell": "#012456",
    "Python": "#3572A5", "R": "#198CE7", "Ruby": "#701516",
    "Rust": "#dea584", "SCSS": "#c6538c", "Scala": "#c22d40",
    "Shell": "#89e051", "Smarty": "#f0c040", "Starlark": "#76d275",
    "Svelte": "#ff3e00", "Swift": "#F05138", "TSQL": "#e38c00",
    "TeX": "#3D6117", "TypeScript": "#3178c6", "VBScript": "#15dcdc",
    "Vim script": "#199f4b", "Vue": "#41b883", "Zig": "#ec915c",
}

# The language that GitHub's language figures count each of these under: every
# "group" in Linguist's lib/linguist/languages.yml, but for the languages of the
# type "data", which the figures leave out.
LANG_GROUPS = {
    "Alpine Abuild": "Shell", "Apollo Guidance Computer": "Assembly",
    "ARM Assembly": "Assembly", "BibTeX": "TeX", "Bison": "Yacc",
    "Bluespec BH": "Bluespec", "C2hs Haskell": "Haskell", "Cairo Zero": "Cairo",
    "CameLIGO": "LigoLANG", "ColdFusion CFC": "ColdFusion", "ECLiPSe": "Prolog",
    "Ecmarkup": "HTML", "Elvish Transcript": "Elvish", "Filterscript": "RenderScript",
    "fish": "Shell", "Fortran Free Form": "Fortran", "Gentoo Ebuild": "Shell",
    "Gentoo Eclass": "Shell", "Glimmer JS": "JavaScript", "Glimmer TS": "TypeScript",
    "Groovy Server Pages": "Groovy", "HTML+ECR": "HTML", "HTML+EEX": "HTML",
    "HTML+ERB": "HTML", "HTML+PHP": "HTML", "HTML+Razor": "HTML",
    "Isabelle ROOT": "Isabelle", "Java Server Pages": "Java",
    "Java Template Engine": "Java", "JavaScript+ERB": "JavaScript", "JFlex": "Lex",
    "Jison": "Yacc", "Jison Lex": "Lex", "Julia REPL": "Julia", "Lean 4": "Lean",
    "Literate Agda": "Agda", "Literate CoffeeScript": "CoffeeScript",
    "Literate Haskell": "Haskell", "M4Sugar": "M4", "Motorola 68K Assembly": "Assembly",
    "MUF": "Forth", "NumPy": "Python", "OpenCL": "C", "OpenRC runscript": "Shell",
    "Parrot Assembly": "Parrot", "Parrot Internal Representation": "Parrot",
    "Pic": "Roff", "PostCSS": "CSS", "Python console": "Python",
    "ReasonLIGO": "LigoLANG", "Roff Manpage": "Roff", "Snakemake": "Python",
    "Tcsh": "Shell", "Terraform Template": "HCL", "TSX": "TypeScript",
    "Unified Parallel C": "C", "Unix Assembly": "Assembly",
}

# Folders whose files GitHub's language figures leave out as code brought in
# from elsewhere: the entries of Linguist's lib/linguist/vendor.yml that end with
# a slash, all of them. Its other entries, which end in some other way, are not
# here. Examples of those are the entries for single files, such as jquery.js,
# for certain files in a named folder, such as the .js files in flow-typed, and
# for a folder named without a closing slash, such as those of tiny_mce and
# CodeMirror.
VENDORED = re.compile("|".join((
    r"(^|/)cache/", r"^[Dd]ependencies/", r"(^|/)dist/", r"^deps/",
    r"(^|/)node_modules/",
    r"(^|/)\.yarn/(releases|plugins|sdks|versions|unplugged)/",
    r"(^|/)bower_components/", r"(^|/)Godeps/_workspace/", r"(^|/)testdata/",
    r"(3rd|[Tt]hird)[-_]?[Pp]arty/", r"(^|/)vendors?/",
    r"(^|/)[Ee]xtern(als?)?/", r"(^|/)[Vv]+endor/", r"^debian/",
    r"(^|/)bootstrap-datepicker/", r"(^|/)\.vscode/", r"(^|/)ace-builds/",
    r"(^|/)MathJax/", r"(^|/)docs?/_?(build|themes?|templates?|static)/",
    r"(^|/)admin_media/", r"(^|/)env/", r"\.xctemplate/", r"\.imageset/",
    r"(^|/)Carthage/", r"(^|/)Sparkle/",
    r"(^|/)(Crashlytics|Fabric|BuddyBuildSDK)\.framework/",
    r"(^|/)gradle/wrapper/", r"(^|/)\.mvn/wrapper/",
    r"(^|/)[Pp]ackages/.+\.\d+/",
    r"(^|/)extjs/(\.sencha|docs|builds|cmd|examples|locale|packages|plugins"
    r"|resources|src|welcome)/",
    r"(^|/)[Tt]ests?/fixtures/", r"(^|/)[Ss]pecs?/fixtures/",
    r"(^|/)inst/extdata/", r"(^|/)puphpet/", r"(^|/)\.google_apis/",
    r"(^|/)\.github/", r"(^|/)\.obsidian/", r"(^|/)\.teamcity/",
    r"(^|/)xvba_modules/",
)))


# The kinds of GraphQL error that a run's log may name. GitHub publishes no list
# of them. These are the ones that its command-line client and other public
# programs look for in its answers and that a query of this script could meet.
GRAPHQL_ERRORS = ("FORBIDDEN", "INSUFFICIENT_SCOPES", "MAX_NODE_LIMIT_EXCEEDED",
                  "NOT_FOUND", "RATE_LIMIT", "RATE_LIMITED", "RESOURCE_LIMITS_EXCEEDED")

# Those of them that say a question asked too much of GitHub, and the statuses
# that end a question which takes too long: 0 stands for no connection, and
# GitHub's documentation names the other two. Beside a question about one
# repository's line counts, each of them hints that this repository is a large
# one.
TOO_MUCH = ("MAX_NODE_LIMIT_EXCEEDED", "RESOURCE_LIMITS_EXCEEDED")
TOO_LONG = (0, 502, 504)


class Stop(Exception):
    """A failure to report in plain words. Its text never holds a
    repository's name, because the run log is public."""


# --------------------------------------------------------------------------
# Talking to GitHub
# --------------------------------------------------------------------------

def _may_go_to(url):
    """The host check. No request, and no header of one, goes to an address
    that does not pass it."""
    return url.startswith(API + "/")


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """Puts the address of a redirect through the host check. Python by itself
    follows a redirect to any host and takes the token along."""

    def redirect_request(self, request, answer, code, message, headers, address):
        if not _may_go_to(address):
            raise Stop("refused a redirect to an address outside https://api.github.com")
        return super().redirect_request(request, answer, code, message, headers, address)


# From here on, urlopen follows redirects by this rule.
urllib.request.install_opener(urllib.request.build_opener(_CheckedRedirects))


def _without_place(what):
    """What an error is about, without the place that says which repository it
    was, for an error that would tell how large that repository is."""
    return re.sub(r"(organization|personal) repository \d.*", "a repository", what)


class GitHub:
    def __init__(self, token, send=None, sleep=time.sleep):
        self._token = token
        self._send = send or self._send_over_https
        self._sleep = sleep
        self.calls = 0

    def _send_over_https(self, method, url, body):
        """Returns (status, headers with lower-case names, body text)."""
        if not _may_go_to(url):
            raise Stop("refused a request to a host other than api.github.com")
        request = urllib.request.Request(url, data=body, method=method)
        request.add_header("Authorization", "Bearer " + self._token)
        request.add_header("Accept", "application/vnd.github+json")
        request.add_header("X-GitHub-Api-Version", API_VERSION)
        request.add_header("User-Agent", "profile-cards")
        if body is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return (response.status,
                        {k.lower(): v for k, v in response.headers.items()},
                        response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as error:
            return (error.code,
                    {k.lower(): v for k, v in error.headers.items()},
                    error.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, OSError):
            return (0, {}, "")

    def call(self, method, url, what, body=None, accept=(), placeless=()):
        """One request, tried again a few times when GitHub asks for a pause
        or has a passing fault. Returns (status, headers, parsed JSON). The
        error for a status named in `placeless` does not say which repository
        it was."""
        for attempt in range(4):
            self.calls += 1
            status, headers, text = self._send(method, url, body)
            if status == 200 or status in accept:
                try:
                    return status, headers, (json.loads(text) if text else None)
                except ValueError:
                    raise Stop("GitHub's answer for %s was not JSON" % what)
            wait = _pause_wanted(status, headers)
            if wait is None or attempt == 3:
                if status in placeless:
                    what = _without_place(what)
                raise Stop("GitHub answered %s for %s%s" % (
                    status or "no connection", what, _reason(text)))
            self._sleep(wait)
        raise Stop("no answer for %s" % what)

    def get(self, path, params, what, accept=()):
        url = API + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        return self.call("GET", url, what, accept=accept)

    def pages(self, path, params, what, accept=()):
        """Every item of a list that GitHub returns in pages. A status named
        in `accept` on the first page means "no such list" and gives none."""
        url = API + path + "?" + urllib.parse.urlencode(params)
        for _ in range(MAX_PAGES):
            status, headers, data = self.call("GET", url, what, accept=accept)
            if status != 200:
                return
            if not isinstance(data, list):
                raise Stop("GitHub's answer for %s was not a list" % what)
            for item in data:
                yield item
            url = _link(headers, "next")
            if url is None:
                return
        # Of a list of one repository's, this does not say which repository it
        # was: the limit tells how many items that repository has at least.
        raise Stop("too many pages for %s" % _without_place(what))

    def search(self, kind, query, what, items=False, newest=False, accept=()):
        """GitHub's search. Returns (total, list of items). All items are
        fetched only when asked for, and at most SEARCH_LIMIT of them. With
        `newest`, the one item returned is the most recent by author date. A
        status named in `accept` gives (0, [])."""
        found = []
        total = None
        page = 1
        while True:
            params = {"q": query, "per_page": 100 if items else 1, "page": page}
            if newest:
                params.update(sort="author-date", order="desc")
            status, _, data = self.get("/search/" + kind, params, what, accept=accept)
            if status != 200:
                return 0, []
            if not isinstance(data, dict) or "total_count" not in data:
                raise Stop("GitHub's answer for %s had no total" % what)
            if data.get("incomplete_results"):
                raise Stop("GitHub's search for %s came back incomplete" % what)
            if total is None:
                total = int(data["total_count"])
            batch = data.get("items") or []
            found.extend(batch)
            if not items or not batch or len(found) >= min(total, SEARCH_LIMIT):
                return total, found
            page += 1
            if page > SEARCH_LIMIT // 100:
                return total, found

    def graphql(self, query, variables, what):
        body = json.dumps({"query": query, "variables": variables}).encode()
        _, _, data = self.call("POST", API + "/graphql", what, body=body, placeless=TOO_LONG)
        if not isinstance(data, dict) or data.get("errors") or not data.get("data"):
            kinds = sorted({e["type"] for e in (data or {}).get("errors", [])
                            if isinstance(e, dict) and e.get("type") in GRAPHQL_ERRORS})
            if any(kind in TOO_MUCH for kind in kinds):
                what = _without_place(what)
            raise Stop("GitHub's GraphQL answer for %s held errors%s" % (
                what, " (" + ", ".join(kinds) + ")" if kinds else ""))
        return data["data"]


def _pause_wanted(status, headers):
    """Seconds to wait before another try, or None when a retry is no use."""
    if status in (0, 500, 502, 503, 504):
        return 5
    if status in (403, 429):
        after = headers.get("retry-after", "")
        if after.isdigit():
            return min(int(after) + 1, 90)
        if headers.get("x-ratelimit-remaining") == "0":
            reset = headers.get("x-ratelimit-reset", "")
            if reset.isdigit():
                wait = int(reset) - int(time.time()) + 2
                return wait if 0 < wait <= 90 else None
    return None


def _reason(text):
    """GitHub's one-line reason, when it is one of the short fixed phrases
    that cannot hold a repository's name."""
    try:
        message = json.loads(text).get("message", "")
    except (ValueError, AttributeError):
        return ""
    known = ("Bad credentials", "Not Found", "Requires authentication",
             "Resource not accessible by personal access token",
             "Resource protected by organization SAML enforcement",
             "API rate limit exceeded", "You have exceeded a secondary rate limit",
             "Validation Failed")
    for phrase in known:
        if message.startswith(phrase):
            return ' ("%s")' % phrase
    return ""


def _link(headers, rel):
    for part in headers.get("link", "").split(","):
        match = re.match(r'\s*<([^>]+)>\s*;\s*rel="([^"]+)"', part)
        if match and match.group(2) == rel:
            if not match.group(1).startswith(API + "/"):
                raise Stop("GitHub pointed to a page on another host")
            return match.group(1)
    return None


# --------------------------------------------------------------------------
# Counting
# --------------------------------------------------------------------------

def _same(a, b):
    return isinstance(a, str) and isinstance(b, str) and a.lower() == b.lower()


def _author(item):
    return (item.get("user") or {}).get("login")


def _when(text):
    """An ISO time from GitHub as an aware datetime, or None."""
    if not isinstance(text, str):
        return None
    try:
        return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _recent(text, since):
    moment = _when(text)
    if moment is None:
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.timezone.utc)
    return moment >= since


def _number_at_end(url):
    tail = str(url).rstrip("/").rsplit("/", 1)[-1]
    return int(tail) if tail.isdigit() else None


def list_own_repositories(gh, login, org):
    """The organization's repositories that the token can read, then the
    account's public ones, each list in alphabetical order."""
    repos = []
    if org:
        listed = list(gh.pages("/orgs/%s/repos" % urllib.parse.quote(org),
                               {"type": "all", "sort": "full_name", "per_page": 100},
                               "the organization's list of repositories"))
        for place, repo in enumerate(listed, 1):
            kind = "private" if repo.get("private") else "public"
            repo["_label"] = "organization repository %d (%s, alphabetical order)" % (place, kind)
            repo["_personal"] = False
        repos.extend(listed)
    listed = list(gh.pages("/users/%s/repos" % urllib.parse.quote(login),
                           {"type": "owner", "sort": "full_name", "per_page": 100},
                           "the account's list of public repositories"))
    for place, repo in enumerate(listed, 1):
        repo["_label"] = "personal repository %d (public, alphabetical order)" % place
        repo["_personal"] = True
    repos.extend(listed)
    return repos


def read_lines(gh, repo, commit, languages):
    """The lines in one repository's code at one commit: of every file whose
    language is among `languages`, or belongs to one of them, and that is not
    generated, a link, a submodule or in a folder of code brought in from
    elsewhere. Returns (lines, whether a file over 1 MB was counted as zero).
    Any other count that is missing stops the run, and so does a repository in
    which no file is counted."""
    label = repo["_label"]
    owner, name = str(repo["full_name"]).split("/", 1)
    what = "the list of files of " + label
    _, _, listing = gh.get("/repos/%s/git/trees/%s" % (
        urllib.parse.quote(str(repo["full_name"])), commit), {"recursive": 1}, what)
    if not isinstance(listing, dict) or not isinstance(listing.get("tree"), list):
        raise Stop("GitHub's answer for %s was not a list" % what)
    # This error does not say which repository it was: GitHub cuts only a list
    # over its limit, so the place would tell how large that repository is.
    if listing.get("truncated") is not False:
        raise Stop("GitHub cut a repository's list of files short")

    # The files to count in each folder, and how many entries each folder has,
    # which is what one question about it costs GitHub. A submodule is of the
    # type "commit", and a symbolic link has the mode 120000.
    files, entries = {}, {}
    for item in listing["tree"]:
        folder, _, file = item["path"].rpartition("/")
        entries[folder] = entries.get(folder, 0) + 1
        if (item["type"] == "blob" and item["mode"] != "120000"
                and not VENDORED.search(item["path"])):
            files.setdefault(folder, {})[file] = item.get("size")

    # Folders of any depth share a request until it is full. GitHub has no
    # pages for a folder, so a folder larger than that has a request of its own.
    batches, room = [], 0
    for folder in sorted(files):
        if entries[folder] > room:
            batches.append([])
            room = ENTRIES_PER_REQUEST
        batches[-1].append(folder)
        room -= entries[folder]

    what = "the line counts of " + label
    lines, zeroed, counted = 0, False, False
    for batch in batches:
        keys = ["f%d" % place for place in range(len(batch))]
        query = ("query($owner: String!, $name: String!, %s) "
                 "{ repository(owner: $owner, name: $name) { %s } } "
                 "fragment folder on Tree "
                 "{ entries { name lineCount isGenerated language { name } } }" % (
                     ", ".join("$%s: String!" % key for key in keys),
                     " ".join("%s: object(expression: $%s) { ...folder }" % (key, key)
                              for key in keys)))
        variables = {"owner": owner, "name": name}
        variables.update((key, "%s:%s" % (commit, folder)) for key, folder in zip(keys, batch))
        answer = gh.graphql(query, variables, what).get("repository") or {}
        for key, folder in zip(keys, batch):
            described = {entry["name"]: entry
                         for entry in (answer.get(key) or {}).get("entries") or [] if entry}
            for file, size in files[folder].items():
                # Like the error for a cut list of files, this one does not
                # say which repository it was.
                if file not in described:
                    raise Stop("GitHub cut a repository's line counts short")
                entry = described[file]
                language = (entry["language"] or {}).get("name")
                if entry["isGenerated"] or not (
                        language in languages or LANG_GROUPS.get(language) in languages):
                    continue
                counted = True
                if not entry["lineCount"] and isinstance(size, int) and size > LARGE_FILE:
                    zeroed = True
                elif isinstance(entry["lineCount"], int):
                    lines += entry["lineCount"]
                else:
                    raise Stop("GitHub gave no line count for a file of " + label)
    if not counted:
        raise Stop("GitHub names a language for %s, but no file there was counted" % label)
    return lines, zeroed


def read_repository(gh, repo, login, year_ago):
    """Everything the cards need from one of the account's own repositories."""
    path = "/repos/" + urllib.parse.quote(str(repo["full_name"]))
    label = repo["_label"]
    fork = bool(repo.get("fork"))
    out = {"stars": 0, "languages": {}, "commits": 0, "lines": 0,
           "lines_zeroed": False, "prs": 0, "merged": 0,
           "issues": 0, "prs_commented": 0, "prs_reviewed": 0,
           "issues_commented": 0, "touched": False, "touched_recently": False}

    if not fork:
        out["stars"] = int(repo.get("stargazers_count") or 0)
        _, _, languages = gh.get(path + "/languages", None, "the languages of " + label)
        if isinstance(languages, dict):
            out["languages"] = {str(name): int(size) for name, size in languages.items()
                                if isinstance(size, int) and size > 0}
        # Every commit on the default branch is listed, and the account's are
        # counted by the author GitHub shows for each one. The list's own
        # author filter is not used: it misses commits made under an address
        # the account has since dropped. 409 is GitHub's answer for a
        # repository with no commits yet.
        head = None      # the head of the branch, which the list starts with
        for commit in gh.pages(path + "/commits", {"per_page": 100},
                               "the commits in " + label, accept=(409,)):
            head = head or commit["sha"]
            if _same((commit.get("author") or {}).get("login"), login):
                out["commits"] += 1
                out["touched"] = True
                date = ((commit.get("commit") or {}).get("author") or {}).get("date")
                out["touched_recently"] |= _recent(date, year_ago)
        if out["languages"] and head:
            out["lines"], out["lines_zeroed"] = read_lines(gh, repo, head, out["languages"])

    others_prs = set()
    # A repository with pull requests switched off in its settings answers
    # 404 for its list of pull requests, so it is not asked for one.
    if repo.get("has_pull_requests", True):
        for pr in gh.pages(path + "/pulls", {"state": "all", "per_page": 100},
                           "the pull requests of " + label):
            if _same(_author(pr), login):
                out["prs"] += 1
                if pr.get("merged_at"):
                    out["merged"] += 1
                if not fork:
                    out["touched"] = True
                    out["touched_recently"] |= _recent(pr.get("created_at"), year_ago)
            elif isinstance(pr.get("number"), int):
                others_prs.add(pr["number"])

    others_issues = set()
    if repo.get("has_issues"):
        # The list also returns pull requests; those are counted above.
        for issue in gh.pages(path + "/issues", {"state": "all", "per_page": 100},
                              "the issues of " + label, accept=(404, 410)):
            if "pull_request" in issue:
                continue
            if _same(_author(issue), login):
                out["issues"] += 1
                if not fork:
                    out["touched"] = True
                    out["touched_recently"] |= _recent(issue.get("created_at"), year_ago)
            elif isinstance(issue.get("number"), int):
                others_issues.add(issue["number"])

    # Comments and reviews count only on other people's pull requests and
    # issues, so a repository without any needs no further requests.
    if others_prs or others_issues:
        commented = set()
        for comment in gh.pages(path + "/issues/comments", {"per_page": 100},
                                "the comments in " + label):
            if _same(_author(comment), login):
                commented.add(_number_at_end(comment.get("issue_url")))
        if others_prs:
            for comment in gh.pages(path + "/pulls/comments", {"per_page": 100},
                                    "the review comments in " + label):
                if _same(_author(comment), login):
                    commented.add(_number_at_end(comment.get("pull_request_url")))
        out["prs_commented"] = len(commented & others_prs)
        out["issues_commented"] = len(commented & others_issues)
        for number in sorted(others_prs):
            for review in gh.pages("%s/pulls/%d/reviews" % (path, number), {"per_page": 100},
                                   "the reviews of a pull request in " + label):
                if _same(_author(review), login) and review.get("state") != "PENDING":
                    out["prs_reviewed"] += 1
                    break
    return out


def read_elsewhere(gh, login, org, year_ago):
    """The account's public work in repositories of other owners."""
    outside = "-user:%s" % login + (" -org:%s" % org if org else "")
    out = {"repos": set(), "repos_recent": set(), "commits": 0}

    def note(item):
        parts = str(item.get("repository_url", "")).rstrip("/").rsplit("/", 2)
        if len(parts) == 3:
            name = "/".join(parts[-2:]).lower()
            out["repos"].add(name)
            if _recent(item.get("created_at"), year_ago):
                out["repos_recent"].add(name)

    out["prs"], found = gh.search("issues", "author:%s type:pr %s" % (login, outside),
                                  "pull requests elsewhere", items=True)
    for item in found:
        note(item)
    out["merged"], _ = gh.search("issues", "author:%s type:pr is:merged %s" % (login, outside),
                                 "merged pull requests elsewhere")
    out["issues"], found = gh.search("issues", "author:%s type:issue %s" % (login, outside),
                                     "issues elsewhere", items=True)
    for item in found:
        note(item)
    out["prs_commented"], _ = gh.search(
        "issues", "commenter:%s -author:%s type:pr %s" % (login, login, outside),
        "pull requests commented on elsewhere")
    out["prs_reviewed"], _ = gh.search(
        "issues", "reviewed-by:%s -author:%s type:pr %s" % (login, login, outside),
        "pull requests reviewed elsewhere")
    out["issues_commented"], _ = gh.search(
        "issues", "commenter:%s -author:%s type:issue %s" % (login, login, outside),
        "issues commented on elsewhere")

    # Commits are counted in the repositories found above, the way GitHub
    # counts them on a profile: where the account also opened a pull request
    # or an issue. One search for all commits would count a commit once for
    # every unrelated copy of a repository that carries it. 422 is GitHub's
    # answer for a repository that can no longer be searched.
    for name in sorted(out["repos"]):
        commits, found = gh.search("commits", "author:%s repo:%s" % (login, name),
                                   "commits in a public repository of another owner",
                                   newest=True, accept=(422,))
        out["commits"] += commits
        if found:
            date = ((found[0].get("commit") or {}).get("author") or {}).get("date")
            if _recent(date, year_ago):
                out["repos_recent"].add(name)
    return out


PROFILE_QUERY = """
query($login: String!) {
  user(login: $login) {
    name
    followers { totalCount }
    repositoryDiscussions { totalCount }
    repositoryDiscussionComments(onlyAnswers: true) { totalCount }
    contributionsCollection {
      contributionYears
      totalPullRequestReviewContributions
    }
  }
}
"""


def read_profile(gh, login, this_year):
    """GitHub's own figures for the account."""
    user = gh.graphql(PROFILE_QUERY, {"login": login}, "the account's profile").get("user")
    if not user:
        raise Stop("GitHub does not know the account named in STATS_LOGIN")
    collection = user["contributionsCollection"]
    years = sorted(y for y in collection["contributionYears"]
                   if isinstance(y, int) and 2007 <= y <= this_year)
    total = 0
    if years:
        parts = [
            'y%d: contributionsCollection(from: "%d-01-01T00:00:00Z", to: "%d-12-31T23:59:59Z")'
            " { contributionCalendar { totalContributions } }" % (year, year, year)
            for year in years]
        query = "query($login: String!) { user(login: $login) { %s } }" % " ".join(parts)
        answer = gh.graphql(query, {"login": login}, "the contribution calendar")["user"]
        total = sum(int(answer["y%d" % year]["contributionCalendar"]["totalContributions"])
                    for year in years)
    return {
        "name": user.get("name") or login,
        "followers": int(user["followers"]["totalCount"]),
        "discussions_started": int(user["repositoryDiscussions"]["totalCount"]),
        "discussions_answered": int(user["repositoryDiscussionComments"]["totalCount"]),
        "reviews": int(collection["totalPullRequestReviewContributions"]),
        "contributions": total,
    }


def gather(gh, login, org, expect_private, now):
    year_ago = now - dt.timedelta(days=365)
    profile = read_profile(gh, login, now.year)
    repos = list_own_repositories(gh, login, org)
    private = sum(1 for r in repos if r.get("private"))
    if expect_private and not private:
        raise Stop("the token shows no private repository in the organization, so it is "
                   "not approved there, has expired, or has lost its access. Nothing was "
                   "drawn, and the last good cards stay in place")

    totals = {key: 0 for key in ("stars", "commits", "lines", "prs", "merged", "issues",
                                 "prs_commented", "prs_reviewed", "issues_commented")}
    languages = {}
    lines_zeroed = False
    contributed, contributed_recently = 0, 0
    for repo in repos:
        seen = read_repository(gh, repo, login, year_ago)
        for key in totals:
            totals[key] += seen[key]
        lines_zeroed |= seen["lines_zeroed"]
        for name, size in seen["languages"].items():
            languages[name] = languages.get(name, 0) + size
        if not repo["_personal"] and seen["touched"]:
            contributed += 1
            contributed_recently += 1 if seen["touched_recently"] else 0

    elsewhere = read_elsewhere(gh, login, org, year_ago)
    for key in ("commits", "prs", "merged", "issues",
                "prs_commented", "prs_reviewed", "issues_commented"):
        totals[key] += elsewhere[key]

    if not languages:
        raise Stop("no language figures came back, so nothing was drawn")

    stats = dict(totals)
    stats.update(profile)
    stats["lines_zeroed"] = lines_zeroed
    stats["contributed"] = contributed + len(elsewhere["repos"])
    stats["contributed_recently"] = contributed_recently + len(elsewhere["repos_recent"])
    return stats, languages


def rank_of(stats):
    """Port of calculateRank from github-readme-stats (see the top of this
    file), with all commits counted. Returns (level, percentile)."""
    def exponential(x):
        return 1 - 2 ** -x

    def log_normal(x):
        return x / (1 + x)

    score = 1 - (2 * exponential(stats["commits"] / 1000)
                 + 3 * exponential(stats["prs"] / 50)
                 + 1 * exponential(stats["issues"] / 25)
                 + 1 * exponential(stats["reviews"] / 2)
                 + 4 * log_normal(stats["stars"] / 50)
                 + 1 * log_normal(stats["followers"] / 10)) / 12
    percentile = score * 100
    for limit, level in zip((1, 12.5, 25, 37.5, 50, 62.5, 75, 87.5, 100),
                            ("S", "A+", "A", "A-", "B+", "B", "B-", "C+", "C")):
        if percentile <= limit:
            return level, percentile
    return "C", percentile


# --------------------------------------------------------------------------
# Drawing
# --------------------------------------------------------------------------

def short(number):
    if abs(number) < 1000:
        return str(number)
    size, unit = (1000, "k") if abs(number) < 1000000 else (1000000, "M")
    return ("%.1f" % (number / size)).rstrip("0").rstrip(".") + unit


def _star():
    points = []
    for i in range(10):
        radius = 7.2 if i % 2 == 0 else 3.0
        angle = math.radians(-90 + i * 36)
        points.append("%.2f,%.2f" % (8 + radius * math.cos(angle),
                                     8.4 + radius * math.sin(angle)))
    return '<polygon class="solid" points="%s"/>' % " ".join(points)


_BUBBLE = ('<path class="line" d="M3 2.5h10a1.5 1.5 0 0 1 1.5 1.5v6a1.5 1.5 0 0 1-1.5 1.5'
           'H8.5L5 14.5v-3H3A1.5 1.5 0 0 1 1.5 10V4A1.5 1.5 0 0 1 3 2.5z"/>')

ICONS = {
    "star": _star(),
    "bars": ('<rect class="solid" x="2" y="8.5" width="3" height="6" rx=".6"/>'
             '<rect class="solid" x="6.5" y="5" width="3" height="9.5" rx=".6"/>'
             '<rect class="solid" x="11" y="1.5" width="3" height="13" rx=".6"/>'),
    "commit": ('<circle class="line" cx="8" cy="8" r="3"/>'
               '<path class="line" d="M1 8h4M11 8h4"/>'),
    "lines": '<path class="line" d="M2 3.5h7M5 6.5h9M5 9.5h6M2 12.5h4.5"/>',
    "pr": ('<circle class="line" cx="4" cy="3.5" r="1.75"/>'
           '<circle class="line" cx="4" cy="12.5" r="1.75"/>'
           '<circle class="line" cx="12" cy="12.5" r="1.75"/>'
           '<path class="line" d="M4 5.25v5.5M12 10.75V6.5a3 3 0 0 0-3-3H7.5"/>'),
    "merged": ('<circle class="line" cx="4" cy="3.5" r="1.75"/>'
               '<circle class="line" cx="4" cy="12.5" r="1.75"/>'
               '<circle class="line" cx="12" cy="8" r="1.75"/>'
               '<path class="line" d="M4 5.25v5.5M4 5.25c0 2.75 2.5 2.75 6.25 2.75"/>'),
    "percent": ('<circle class="line" cx="4.5" cy="4.5" r="2"/>'
                '<circle class="line" cx="11.5" cy="11.5" r="2"/>'
                '<path class="line" d="M12.5 3.5l-9 9"/>'),
    "eye": ('<path class="line" d="M1.5 8C4 3.5 12 3.5 14.5 8 12 12.5 4 12.5 1.5 8z"/>'
            '<circle class="line" cx="8" cy="8" r="2"/>'),
    "issue": ('<circle class="line" cx="8" cy="8" r="6.25"/>'
              '<circle class="solid" cx="8" cy="8" r="1.6"/>'),
    "bubble": _BUBBLE,
    "answer": _BUBBLE + '<path class="line" d="M5.5 7l1.8 1.8 3.4-3.6"/>',
    "comments": (_BUBBLE + '<circle class="solid" cx="5.2" cy="7" r=".9"/>'
                 '<circle class="solid" cx="8" cy="7" r=".9"/>'
                 '<circle class="solid" cx="10.8" cy="7" r=".9"/>'),
    "book": ('<path class="line" d="M4 1.5h8.5a1 1 0 0 1 1 1v12H4.25a1.75 1.75 0 0 1 0-3.5'
             'h9.25M2.5 12.75V3a1.5 1.5 0 0 1 1.5-1.5"/>'),
}


def stats_rows(stats):
    share = stats["merged"] / stats["prs"] * 100 if stats["prs"] else 0.0
    return [
        ("star", "Total Stars Earned", short(stats["stars"])),
        ("bars", "Total Contributions", short(stats["contributions"])),
        ("commit", "Total Commits", short(stats["commits"])),
        ("lines", "Total Lines of Code", short(stats["lines"])),
        ("pr", "Total PRs", short(stats["prs"])),
        ("merged", "Total PRs Merged", short(stats["merged"])),
        ("percent", "Merged PRs Percentage", "%.2f %%" % share),
        ("eye", "Total PRs Reviewed", short(stats["reviews"])),
        ("issue", "Total Issues", short(stats["issues"])),
        ("bubble", "Total Discussions Started", short(stats["discussions_started"])),
        ("answer", "Total Discussions Answered", short(stats["discussions_answered"])),
        ("comments", "PRs Commented", short(stats["prs_commented"])),
        ("eye", "PRs Reviewed", short(stats["prs_reviewed"])),
        ("comments", "Issues Commented", short(stats["issues_commented"])),
        ("book", "Contributed to (last year)", short(stats["contributed_recently"])),
        ("book", "Contributed to (all time)", short(stats["contributed"])),
    ]


def _possessive(name):
    return name + ("'" if name.endswith(("s", "S")) else "'s")


def draw_stats_card(stats):
    rows = stats_rows(stats)
    level, percentile = rank_of(stats)
    width, line = 467, 25
    height = max(45 + (len(rows) + 1) * line, 150)
    title = html.escape("%s GitHub Stats" % _possessive(stats["name"]))
    summary = html.escape(", ".join("%s: %s" % (label, value) for _, label, value in rows))
    ring = 2 * math.pi * 40
    filled = ring * (100 - min(max(percentile, 0), 100)) / 100

    body = []
    for place, (icon, label, value) in enumerate(rows):
        body.append(
            '<g transform="translate(25, %d)">'
            '<svg class="icon" viewBox="0 0 16 16" width="16" height="16">%s</svg>'
            '<text class="stat" x="25" y="12.5">%s:</text>'
            '<text class="stat" x="236" y="12.5">%s</text></g>'
            % (place * line, ICONS[icon], html.escape(label), html.escape(value)))

    return "\n".join([
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
        'fill="none" role="img" aria-labelledby="titleId descId">' % (width, height, width, height),
        '<title id="titleId">%s, Rank: %s</title>' % (title, html.escape(level)),
        '<desc id="descId">%s</desc>' % summary,
        "<style>",
        ".header { font: 600 18px %s; fill: %s; }" % (FONT, TITLE_COLOR),
        ".stat { font: 700 14px %s; fill: %s; }" % (FONT, TEXT_COLOR),
        ".rank { font: 800 24px %s; fill: %s; }" % (FONT, TEXT_COLOR),
        ".icon .line { fill: none; stroke: %s; stroke-width: 1.5; stroke-linecap: round; "
        "stroke-linejoin: round; }" % ICON_COLOR,
        ".icon .solid { fill: %s; stroke: none; }" % ICON_COLOR,
        "</style>",
        '<rect x="0.5" y="0.5" rx="4.5" width="%d" height="%d" fill="%s" stroke="%s"/>'
        % (width - 1, height - 1, BG_COLOR, BORDER_COLOR),
        '<text class="header" x="25" y="35">%s</text>' % title,
        '<g transform="translate(%.1f, %.1f)">' % (380.5, 55 + height / 2 - 50 + 8),
        '<circle r="40" stroke="%s" stroke-width="6" opacity="0.2"/>' % TITLE_COLOR,
        '<circle r="40" stroke="%s" stroke-width="6" stroke-linecap="round" opacity="0.8" '
        'stroke-dasharray="%.2f %.2f" transform="rotate(-90)"/>' % (TITLE_COLOR, filled, ring),
        '<text class="rank" x="0" y="0" text-anchor="middle" dominant-baseline="central">'
        "%s</text>" % html.escape(level),
        "</g>",
        '<g transform="translate(0, 55)">',
        "\n".join(body),
        "</g>",
        "</svg>",
        "",
    ])


def top_languages(languages):
    """The largest languages by bytes of code, with their share of the ones
    shown, as (name, percent) pairs."""
    top = sorted(languages.items(), key=lambda pair: (-pair[1], pair[0]))[:LANGS_SHOWN]
    total = sum(size for _, size in top)
    return [(name, size / total * 100) for name, size in top]


def draw_languages_card(languages):
    shown = top_languages(languages)
    width = 350
    height = 215 + max(len(shown) - 5, 0) * 32
    cx, cy, radius, stroke = 242.0, 55 + 72.0 + max(len(shown) - 5, 0) * 16, 56.67, 12
    ring = 2 * math.pi * radius
    summary = html.escape(", ".join("%s %.2f%%" % pair for pair in shown))

    legend, arcs, start = [], [], 0.0
    for place, (name, percent) in enumerate(shown):
        colour = LANG_COLORS.get(name, DEFAULT_LANG_COLOR)
        legend.append(
            '<g transform="translate(25, %d)"><circle cx="5" cy="6" r="5" fill="%s"/>'
            '<text class="lang" x="15" y="10">%s %.2f%%</text></g>'
            % (55 + place * 32, colour, html.escape(name), percent))
        length = ring * percent / 100
        arcs.append(
            '<circle cx="%.2f" cy="%.2f" r="%.2f" stroke="%s" stroke-width="%d" '
            'stroke-dasharray="%.3f %.3f" stroke-dashoffset="%.3f" '
            'transform="rotate(-90 %.2f %.2f)"/>'
            % (cx, cy, radius, colour, stroke, length, ring, -start, cx, cy))
        start += length

    return "\n".join([
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
        'fill="none" role="img" aria-labelledby="titleId descId">' % (width, height, width, height),
        '<title id="titleId">Most Used Languages</title>',
        '<desc id="descId">%s</desc>' % summary,
        "<style>",
        ".header { font: 600 18px %s; fill: %s; }" % (FONT, TITLE_COLOR),
        ".lang { font: 400 11px %s; fill: %s; }" % (FONT, TEXT_COLOR),
        "</style>",
        '<rect x="0.5" y="0.5" rx="4.5" width="%d" height="%d" fill="%s" stroke="%s"/>'
        % (width - 1, height - 1, BG_COLOR, BORDER_COLOR),
        '<text class="header" x="25" y="35">Most Used Languages</text>',
        "\n".join(legend),
        "\n".join(arcs),
        "</svg>",
        "",
    ])


# --------------------------------------------------------------------------
# Running
# --------------------------------------------------------------------------

def write_cards(folder, cards):
    """Writes every card, or none: each goes to a temporary file first."""
    os.makedirs(folder, exist_ok=True)
    staged = []
    for name, text in cards:
        target = os.path.join(folder, name)
        with open(target + ".new", "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        staged.append(target)
    for target in staged:
        os.replace(target + ".new", target)


def main(environ=os.environ, gh=None, now=None, out=sys.stdout):
    token = environ.get("STATS_TOKEN", "").strip()
    login = environ.get("STATS_LOGIN", "").strip()
    org = environ.get("STATS_ORG", "").strip()
    folder = environ.get("STATS_OUT", "").strip() or "profile"
    expect_private = environ.get("STATS_EXPECT_PRIVATE", "1").strip() != "0"
    try:
        if not token:
            raise Stop("STATS_TOKEN is empty: the repository secret is missing")
        for name, value in (("STATS_LOGIN", login), ("STATS_ORG", org or "x")):
            if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", value):
                raise Stop("%s is not a GitHub account name" % name)
        gh = gh or GitHub(token)
        now = now or dt.datetime.now(dt.timezone.utc)
        stats, languages = gather(gh, login, org, expect_private and bool(org), now)
        cards = [("stats.svg", draw_stats_card(stats)),
                 ("top-langs.svg", draw_languages_card(languages))]
        write_cards(folder, cards)
    except Stop as stop:
        print("Stopped: %s." % stop, file=out)
        return 1
    except Exception as error:  # the message may hold a name, so it is not printed
        line = error.__traceback__
        while line.tb_next:
            line = line.tb_next
        print("Stopped: an unexpected %s at line %d of the script. Nothing was written."
              % (type(error).__name__, line.tb_lineno), file=out)
        return 1

    level, _ = rank_of(stats)
    print("Every figure was read, with %d requests." % gh.calls, file=out)
    for _, label, value in stats_rows(stats):
        print("  %s: %s" % (label, value), file=out)
    print("  Rank: %s" % level, file=out)
    print("  Languages: %s" % ", ".join("%s %.2f%%" % pair for pair in top_languages(languages)),
          file=out)
    if stats["lines_zeroed"]:
        print("At least one file over 1 MB had no line count from GitHub and was counted "
              "as zero lines.", file=out)
    print("Wrote %s." % " and ".join(os.path.join(folder, name) for name, _ in cards), file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
