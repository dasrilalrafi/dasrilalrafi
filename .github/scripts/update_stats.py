#!/usr/bin/env python3
"""Generate live, cache-free GitHub stats & language SVGs + sync 3D contribution total."""

import datetime
import glob
import html
import json
import math
import os
import re
import time
import urllib.error
import urllib.request

USERNAME = os.environ.get("USERNAME", "dasrilalrafi")
GITHUB_TOKEN = os.environ.get("GH_STATS_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
HAS_PRIVATE_TOKEN = bool(os.environ.get("GH_STATS_TOKEN"))

# Extra public collaborator repositories to include in public language totals
EXTRA_COLLAB_REPOS = [
    "Zaidan59/Capstone-11-Web",
    "Fabverse0/ProjectUAS-Shopping",
]

LANG_COLORS = {
    "JavaScript": "#f7df1e",
    "TypeScript": "#3178c6",
    "Kotlin": "#7f52ff",
    "Java": "#ff9f1c",
    "C++": "#f15bb5",
    "C": "#00bbf9",
    "CSS": "#9b5de5",
    "HTML": "#ff595e",
    "Python": "#00f5d4",
    "PHP": "#777bb4",
    "SQL": "#38bdf8",
    "Shell": "#4ade80",
}


def fetch_text(url: str, headers: dict | None = None) -> str:
    hdrs = {"User-Agent": "Mozilla/5.0 (GitHub-Profile-Stats-Updater)"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", "ignore")


def fetch_json(url: str, token: str = "") -> object:
    hdrs = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    return json.loads(fetch_text(url, hdrs))


def parse_contributions_graphql(username: str, token: str) -> tuple[int, dict[str, int]] | None:
    query = """
    query($login: String!) {
      user(login: $login) {
        contributionsCollection {
          restrictedContributionsCount
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                date
                contributionCount
              }
            }
          }
        }
      }
    }
    """
    payload = json.dumps({"query": query, "variables": {"login": username}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (GitHub-Profile-Stats-Updater)",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
        cal = data["data"]["user"]["contributionsCollection"]["contributionCalendar"]
        total = int(cal["totalContributions"])
        days: dict[str, int] = {}
        for wk in cal.get("weeks", []):
            for d in wk.get("contributionDays", []):
                days[d["date"]] = int(d["contributionCount"])
        print(f"GraphQL contributions fetched: total={total}, days={len(days)}")
        return total, days
    except Exception as exc:
        print("GraphQL contributions fallback to HTML:", exc)
        return None


def parse_contributions(username: str) -> dict:
    days: dict[str, int] = {}
    total_contribs = 0

    if HAS_PRIVATE_TOKEN and GITHUB_TOKEN:
        gql_res = parse_contributions_graphql(username, GITHUB_TOKEN)
        if gql_res is not None:
            total_contribs, days = gql_res

    if not days:
        url = f"https://github.com/users/{username}/contributions?_={int(time.time())}"
        raw = fetch_text(
            url,
            {
                "Cookie": "tz=Asia%2FJakarta",
                "Cache-Control": "no-cache",
                "Pragma": "no-cache",
                "X-Requested-With": "XMLHttpRequest",
            },
        )

        m_total = re.search(r"(\d[\d,]*)\s+contributions?\s+in\s+the\s+last\s+year", raw)
        total_contribs = int(m_total.group(1).replace(",", "")) if m_total else 0

        tooltip_counts: dict[str, int] = {}
        for tid, ttext in re.findall(r'<tool-tip[^>]*\bfor="([^"]+)"[^>]*>([^<]+)</tool-tip>', raw):
            mc = re.search(r"(\d[\d,]*)\s+contributions?", ttext)
            tooltip_counts[tid] = int(mc.group(1).replace(",", "")) if mc else 0

        level_fallback = {0: 0, 1: 1, 2: 3, 3: 6, 4: 10}
        for td in re.findall(r"<td\b[^>]*>", raw):
            md = re.search(r'\bdata-date="(\d{4}-\d{2}-\d{2})"', td)
            if not md:
                continue
            dt_str = md.group(1)
            ml = re.search(r'\bdata-level="(\d)"', td)
            lvl = int(ml.group(1)) if ml else 0
            mid = re.search(r'\bid="([^"]+)"', td)
            if mid and mid.group(1) in tooltip_counts:
                cnt = tooltip_counts[mid.group(1)]
            else:
                cnt = level_fallback.get(lvl, 0)
            days[dt_str] = cnt

    sorted_dates = sorted(days.keys())
    today_utc = datetime.datetime.now(datetime.timezone.utc).date()
    wib_today = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=7)).date()
    sorted_dates = [d for d in sorted_dates if datetime.date.fromisoformat(d) <= max(today_utc, wib_today)]

    active_days = sum(1 for d in sorted_dates if days[d] > 0)
    best_day_count = max((days[d] for d in sorted_dates), default=0)

    # Compute longest streak & current streak
    longest_len = 0
    longest_start = ""
    longest_end = ""

    cur_len = 0
    cur_start = ""
    prev_date = None

    for d_str in sorted_dates:
        cnt = days[d_str]
        d_obj = datetime.date.fromisoformat(d_str)
        if cnt > 0:
            if prev_date and (d_obj - prev_date).days == 1 and cur_len > 0:
                cur_len += 1
            else:
                cur_len = 1
                cur_start = d_str
            if cur_len >= longest_len:
                longest_len = cur_len
                longest_start = cur_start
                longest_end = d_str
        else:
            cur_len = 0
        prev_date = d_obj

    # Current streak: walk backwards from most recent date (allow today=0 if yesterday>0)
    c_streak = 0
    c_start = ""
    c_end = ""
    if sorted_dates:
        idx = len(sorted_dates) - 1
        if days[sorted_dates[idx]] == 0 and idx > 0:
            # Check if latest date is today and yesterday had commits
            latest_d = datetime.date.fromisoformat(sorted_dates[idx])
            if (max(today_utc, wib_today) - latest_d).days <= 1:
                idx -= 1
        while idx >= 0 and days[sorted_dates[idx]] > 0:
            if not c_end:
                c_end = sorted_dates[idx]
            c_start = sorted_dates[idx]
            c_streak += 1
            if idx > 0:
                d_curr = datetime.date.fromisoformat(sorted_dates[idx])
                d_prev = datetime.date.fromisoformat(sorted_dates[idx - 1])
                if (d_curr - d_prev).days != 1:
                    break
            idx -= 1

    # Monthly aggregation for last 12 months
    monthly: dict[str, int] = {}
    for d_str in sorted_dates:
        ym = d_str[:7]
        monthly[ym] = monthly.get(ym, 0) + days[d_str]
    last_12_ym = sorted(monthly.keys())[-12:]

    return {
        "total": total_contribs,
        "active_days": active_days,
        "best_day": best_day_count,
        "current_streak": c_streak,
        "current_range": fmt_range(c_start, c_end) if c_streak > 0 else "No active streak",
        "longest_streak": longest_len,
        "longest_range": fmt_range(longest_start, longest_end) if longest_len > 0 else "-",
        "monthly": [(ym, monthly[ym]) for ym in last_12_ym],
    }


def fmt_date_short(d_str: str) -> str:
    if not d_str:
        return ""
    d = datetime.date.fromisoformat(d_str)
    return d.strftime("%d %b")


def fmt_range(start: str, end: str) -> str:
    if not start or not end:
        return "-"
    if start == end:
        return fmt_date_short(start)
    return f"{fmt_date_short(start)} - {fmt_date_short(end)}"


def fetch_graphql_pr_issue_totals(username: str, token: str) -> tuple[int, int]:
    query = """
    query($login: String!) {
      user(login: $login) {
        pullRequests { totalCount }
        issues { totalCount }
        contributionsCollection {
          totalPullRequestContributions
          totalIssueContributions
        }
      }
    }
    """
    payload = json.dumps({"query": query, "variables": {"login": username}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (GitHub-Profile-Stats-Updater)",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
        u = data["data"]["user"]
        pr_tot = max(
            int(u.get("pullRequests", {}).get("totalCount", 0)),
            int(u.get("contributionsCollection", {}).get("totalPullRequestContributions", 0)),
        )
        iss_tot = max(
            int(u.get("issues", {}).get("totalCount", 0)),
            int(u.get("contributionsCollection", {}).get("totalIssueContributions", 0)),
        )
        return pr_tot, iss_tot
    except Exception as exc:
        print("Warning fetching GraphQL PR/issue totals:", exc)
        return 0, 0


def count_private_repo_prs(repo_full_name: str, username: str, token: str) -> int:
    try:
        pulls = fetch_json(f"https://api.github.com/repos/{repo_full_name}/pulls?state=all&per_page=100", token)
        if isinstance(pulls, list):
            return sum(
                1
                for p in pulls
                if isinstance(p, dict) and (p.get("user") or {}).get("login", "").lower() == username.lower()
            )
    except Exception:
        pass
    # Fallback using Contents: Read-only commit messages across up to 8 pages (800 commits)
    pr_nums: set[str] = set()
    try:
        for page in range(1, 9):
            commits = fetch_json(
                f"https://api.github.com/repos/{repo_full_name}/commits?per_page=100&page={page}", token
            )
            if not isinstance(commits, list) or not commits:
                break
            for c in commits:
                if isinstance(c, dict):
                    msg = ((c.get("commit") or {}).get("message") or "")
                    for num in re.findall(r"(?:Merge pull request #|melalui PR #|\bPR #|\(#)(\d+)\b", msg):
                        pr_nums.add(num)
            if len(commits) < 100:
                break
    except Exception as exc:
        print(f"Skipping private PR commit scan for {repo_full_name}: {exc}")
    return len(pr_nums)


def collect_api_stats(username: str, token: str) -> dict:
    user_info = fetch_json(f"https://api.github.com/users/{username}", token)
    assert isinstance(user_info, dict)
    public_repos = int(user_info.get("public_repos", 0))
    followers = int(user_info.get("followers", 0))

    pr_count = 0
    public_pr_count = 0
    issue_count = 0
    gql_prs, gql_issues = (fetch_graphql_pr_issue_totals(username, token) if token else (0, 0))
    try:
        prs = fetch_json(f"https://api.github.com/search/issues?q=author:{username}+type:pr&per_page=1", token)
        if isinstance(prs, dict):
            pr_count = int(prs.get("total_count", 0))
        pub_prs = fetch_json(
            f"https://api.github.com/search/issues?q=author:{username}+type:pr+is:public&per_page=1", token
        )
        if isinstance(pub_prs, dict):
            public_pr_count = int(pub_prs.get("total_count", 0))
        iss = fetch_json(f"https://api.github.com/search/issues?q=author:{username}+type:issue&per_page=1", token)
        if isinstance(iss, dict):
            issue_count = int(iss.get("total_count", 0))
    except Exception as exc:
        print("Warning fetching PR/issue search:", exc)

    lang_bytes: dict[str, int] = {}
    repo_full_names: list[str] = []
    private_repo_names: list[str] = []

    if HAS_PRIVATE_TOKEN:
        repos = fetch_json("https://api.github.com/user/repos?per_page=100&affiliation=owner", token)
    else:
        repos = fetch_json(f"https://api.github.com/users/{username}/repos?per_page=100&type=owner", token)

    total_owned_repos = 0
    if isinstance(repos, list):
        for r in repos:
            if isinstance(r, dict):
                total_owned_repos += 1
                fn = r.get("full_name", "")
                if r.get("private") and fn:
                    private_repo_names.append(fn)
                if not r.get("fork"):
                    if fn and fn.lower() != f"{username}/{username}".lower():
                        repo_full_names.append(fn)

    private_prs_sum = 0
    if HAS_PRIVATE_TOKEN and private_repo_names:
        for pfn in private_repo_names:
            private_prs_sum += count_private_repo_prs(pfn, username, token)

    pr_count = max(pr_count, gql_prs, public_pr_count + private_prs_sum)
    issue_count = max(issue_count, gql_issues)
    print(
        f"PR totals resolved: final={pr_count} (gql={gql_prs}, search={public_pr_count}, private_repos={private_prs_sum})"
    )

    extras = ["Fabverse0/ProjectUAS-Shopping"] if HAS_PRIVATE_TOKEN else EXTRA_COLLAB_REPOS
    for extra in extras:
        if extra not in repo_full_names:
            repo_full_names.append(extra)

    stars = 0
    if isinstance(repos, list):
        for r in repos:
            if isinstance(r, dict):
                stars += int(r.get("stargazers_count", 0))

    for fn in repo_full_names:
        try:
            ldata = fetch_json(f"https://api.github.com/repos/{fn}/languages", token)
            if isinstance(ldata, dict):
                for lang, bcount in ldata.items():
                    lang_bytes[lang] = lang_bytes.get(lang, 0) + int(bcount)
        except Exception as exc:
            print(f"Skipping languages for {fn}: {exc}")

    return {
        "public_repos": total_owned_repos if HAS_PRIVATE_TOKEN else public_repos,
        "repos_label": "Total Repos" if HAS_PRIVATE_TOKEN else "Public Repos",
        "followers": followers,
        "prs": pr_count,
        "issues": issue_count,
        "stars": stars,
        "languages": lang_bytes,
        "repo_count_scanned": len(repo_full_names),
    }


def build_3d_donut_group(lang_bytes: dict[str, int]) -> str:
    total_b = sum(lang_bytes.values())
    if total_b <= 0:
        return ""
    sorted_l = sorted(lang_bytes.items(), key=lambda kv: kv[1], reverse=True)
    if len(sorted_l) > 5:
        top_items = list(sorted_l[:5])
        other_b = sum(v for _, v in sorted_l[5:])
        if other_b > 0:
            top_items.append(("other", other_b))
    else:
        top_items = list(sorted_l)

    n = len(top_items)
    step_y = 31.0
    first_center_y = 130.0 - ((n - 1) * step_y) / 2.0

    rects = []
    texts = []
    paths = []
    a0 = 0.0

    for i, (lname, bval) in enumerate(top_items):
        col = "#444444" if lname == "other" else LANG_COLORS.get(lname, "#38bdf8")
        # 10-step staggered fade-in matching yoshi389111
        vals = []
        for k in range(10):
            v = min(1.0, max(0.0, (k - i) * 0.2))
            vals.append("0" if v == 0 else ("1" if v >= 1 else f"{v:.1f}"))
        anim = f'<animate attributeName="fill-opacity" values="{";".join(vals)}" dur="3s" repeatCount="1"></animate>'

        cy = first_center_y + i * step_y
        ry = cy - 10.833
        rects.append(
            f'<rect x="0" y="{ry:.3f}" width="21.667" height="21.667" fill="{col}" class="stroke-bg" stroke-width="1px">{anim}</rect>'
        )
        pct_disp = (bval / total_b) * 100.0
        texts.append(
            f'<text dominant-baseline="middle" x="26" y="{cy:.3f}" class="fill-fg" font-size="21.667px">{html.escape(lname)}{anim}</text>'
        )

        frac = bval / total_b
        delta = min(frac * 2.0 * math.pi, 2.0 * math.pi - 1e-4)
        a1 = a0 + delta
        large_arc = 1 if delta > math.pi else 0

        x0_o, y0_o = 117.0 * math.sin(a0), -117.0 * math.cos(a0)
        x1_o, y1_o = 117.0 * math.sin(a1), -117.0 * math.cos(a1)
        x1_i, y1_i = 65.0 * math.sin(a1), -65.0 * math.cos(a1)
        x0_i, y0_i = 65.0 * math.sin(a0), -65.0 * math.cos(a0)

        d_attr = (
            f"M{x0_o:.3f},{y0_o:.3f}"
            f"A117,117,0,{large_arc},1,{x1_o:.3f},{y1_o:.3f}"
            f"L{x1_i:.3f},{y1_i:.3f}"
            f"A65,65,0,{large_arc},0,{x0_i:.3f},{y0_i:.3f}Z"
        )
        paths.append(
            f'<path d="{d_attr}" style="fill: {col};" class="stroke-bg" stroke-width="2px">'
            f"<title>{html.escape(lname)} {pct_disp:.1f}%</title>{anim}</path>"
        )
        a0 = a1

    return (
        '<g transform="translate(40, 520)">'
        f'<g transform="translate(273, 0)">{"".join(rects)}{"".join(texts)}</g>'
        f'<g transform="translate(130, 130)">{"".join(paths)}</g>'
        "</g>"
    )


def sync_3d_contrib_total(total: int, lang_bytes: dict[str, int] | None = None) -> None:
    pat_total = re.compile(r'(<text[^>]*class="fill-strong"[^>]*>)\d+(</text><text[^>]*>contributions</text>)')
    pat_donut = re.compile(
        r'<g transform="translate\(40,\s*520\)"><g transform="translate\(273,\s*0\)">.*?</g><g transform="translate\(130,\s*130\)">.*?</g></g>',
        re.DOTALL,
    )
    donut_svg = build_3d_donut_group(lang_bytes) if lang_bytes else ""

    for svg_path in glob.glob("profile-3d-contrib/*.svg"):
        with open(svg_path, "r", encoding="utf-8") as f:
            txt = f.read()
        new_txt = txt
        if total > 0:
            new_txt = pat_total.sub(r"\g<1>" + str(total) + r"\2", new_txt)
        if donut_svg:
            new_txt = pat_donut.sub(lambda _m: donut_svg, new_txt)
        if new_txt != txt:
            with open(svg_path, "w", encoding="utf-8") as f:
                f.write(new_txt)
    print(f"Synced 3D contribution total ({total}) and language donut chart")


def build_stats_svg(cstats: dict, astats: dict, updated_wib: str) -> str:
    monthly = cstats["monthly"]
    max_m = max((v for _, v in monthly), default=1) or 1
    month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

    bars_svg = []
    n_bars = len(monthly)
    chart_x0 = 622
    chart_w = 236
    step = chart_w / max(n_bars, 1)
    bar_w = max(10, min(14, step - 6))
    base_y = 198
    max_bar_h = 92

    for i, (ym, val) in enumerate(monthly):
        m_idx = int(ym.split("-")[1]) - 1
        m_lbl = month_names[m_idx][0]
        bx = chart_x0 + i * step + (step - bar_w) / 2
        bh = 4 if val == 0 else max(10, round((val / max_m) * max_bar_h, 1))
        by = round(base_y - bh, 1)
        fill = "#1e293b" if val == 0 else "url(#barNeon)"
        bars_svg.append(
            f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="4" fill="{fill}" />'
        )
        if val > 0:
            bars_svg.append(
                f'<text x="{bx + bar_w / 2:.1f}" y="{by - 5:.1f}" text-anchor="middle" class="mono" font-size="8.5" fill="#00f5d4">{val}</text>'
            )
        bars_svg.append(
            f'<text x="{bx + bar_w / 2:.1f}" y="214" text-anchor="middle" class="mono" font-size="9" fill="#94a3b8">{m_lbl}</text>'
        )

    bars_joined = "\n    ".join(bars_svg)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 248" width="900" height="248" role="img" aria-label="Dasril Al Rafi Live GitHub Stats">
  <defs>
    <linearGradient id="sBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#070b14" />
      <stop offset="50%" stop-color="#0f172a" />
      <stop offset="100%" stop-color="#191030" />
    </linearGradient>
    <linearGradient id="sBorder" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#00f5d4">
        <animate attributeName="stop-color" values="#00f5d4;#9b5de5;#f15bb5;#00bbf9;#00f5d4" dur="6s" repeatCount="indefinite" />
      </stop>
      <stop offset="100%" stop-color="#f15bb5">
        <animate attributeName="stop-color" values="#f15bb5;#00bbf9;#00f5d4;#9b5de5;#f15bb5" dur="6s" repeatCount="indefinite" />
      </stop>
    </linearGradient>
    <linearGradient id="barNeon" x1="0%" y1="100%" x2="0%" y2="0%">
      <stop offset="0%" stop-color="#9b5de5" />
      <stop offset="100%" stop-color="#00f5d4" />
    </linearGradient>
    <style><![CDATA[
      .sans {{ font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, Helvetica, Arial, sans-serif; }}
      .mono {{ font-family: 'JetBrains Mono', 'Fira Code', Consolas, 'Courier New', monospace; }}
      .pulse {{ animation: p 2s ease-in-out infinite; }}
      @keyframes p {{ 0%, 100% {{ opacity: 1; }} 50% {{ opacity: 0.35; }} }}
    ]]></style>
  </defs>

  <rect x="3" y="3" width="894" height="242" rx="18" fill="url(#sBg)" stroke="url(#sBorder)" stroke-width="2.2" />

  <!-- Top Header -->
  <text x="28" y="34" class="sans" font-size="15" font-weight="800" fill="#00f5d4">⚡ LIVE GITHUB OVERVIEW &amp; STREAK</text>
  <circle cx="668" cy="29" r="4" fill="#00f5d4" class="pulse" />
  <text x="872" y="33" text-anchor="end" class="mono" font-size="10.5" fill="#94a3b8">Auto-synced: {html.escape(updated_wib)}</text>

  <!-- Panel 1: Total Contributions & Activity -->
  <rect x="24" y="48" width="276" height="178" rx="13" fill="#0b1120" fill-opacity="0.9" stroke="#1e293b" stroke-width="1.4" />
  <text x="42" y="74" class="sans" font-size="12" font-weight="700" fill="#94a3b8">TOTAL KONTRIBUSI (1 TAHUN)</text>
  <text x="42" y="116" class="mono" font-size="38" font-weight="800" fill="#ffffff">{cstats["total"]}</text>
  <text x="132" y="112" class="sans" font-size="11.5" font-weight="700" fill="#00f5d4">public + private</text>

  <line x1="42" y1="132" x2="282" y2="132" stroke="#1e293b" stroke-width="1" />

  <text x="42" y="156" class="sans" font-size="11.5" fill="#94a3b8">Pull Requests</text>
  <text x="148" y="156" text-anchor="end" class="mono" font-size="13" font-weight="700" fill="#00bbf9">{astats["prs"]}</text>

  <text x="168" y="156" class="sans" font-size="11.5" fill="#94a3b8">Hari Aktif</text>
  <text x="282" y="156" text-anchor="end" class="mono" font-size="13" font-weight="700" fill="#00f5d4">{cstats["active_days"]}</text>

  <text x="42" y="182" class="sans" font-size="11.5" fill="#94a3b8">{html.escape(astats.get("repos_label", "Public Repos"))}</text>
  <text x="148" y="182" text-anchor="end" class="mono" font-size="13" font-weight="700" fill="#fee440">{astats["public_repos"]}</text>

  <text x="168" y="182" class="sans" font-size="11.5" fill="#94a3b8">Rekor Harian</text>
  <text x="282" y="182" text-anchor="end" class="mono" font-size="13" font-weight="700" fill="#f15bb5">{cstats["best_day"]}</text>

  <text x="42" y="208" class="sans" font-size="11.5" fill="#94a3b8">Followers</text>
  <text x="148" y="208" text-anchor="end" class="mono" font-size="13" font-weight="700" fill="#c084fc">{astats["followers"]}</text>

  <text x="168" y="208" class="sans" font-size="11.5" fill="#94a3b8">Issues</text>
  <text x="282" y="208" text-anchor="end" class="mono" font-size="13" font-weight="700" fill="#38bdf8">{astats["issues"]}</text>

  <!-- Panel 2: Streak Stats -->
  <rect x="314" y="48" width="272" height="178" rx="13" fill="#0b1120" fill-opacity="0.9" stroke="#1e293b" stroke-width="1.4" />
  <circle cx="380" cy="112" r="40" fill="none" stroke="#1e293b" stroke-width="5" />
  <circle cx="380" cy="112" r="40" fill="none" stroke="#00f5d4" stroke-width="5" stroke-dasharray="195 60" stroke-linecap="round" />
  <text x="380" y="116" text-anchor="middle" class="mono" font-size="26" font-weight="800" fill="#fee440">{cstats["current_streak"]}</text>
  <text x="380" y="132" text-anchor="middle" class="mono" font-size="9.5" font-weight="700" fill="#00f5d4">HARI</text>

  <text x="438" y="96" class="sans" font-size="12" font-weight="800" fill="#00f5d4">CURRENT STREAK</text>
  <text x="438" y="116" class="mono" font-size="11.5" fill="#e2e8f0">{html.escape(cstats["current_range"])}</text>
  <text x="438" y="134" class="sans" font-size="10.5" fill="#94a3b8">Sinkron otomatis tanpa cache</text>

  <line x1="332" y1="164" x2="568" y2="164" stroke="#1e293b" stroke-width="1" />

  <text x="332" y="190" class="sans" font-size="12" font-weight="700" fill="#f15bb5">🔥 Longest Streak</text>
  <text x="568" y="190" text-anchor="end" class="mono" font-size="15" font-weight="800" fill="#ffffff">{cstats["longest_streak"]} hari</text>
  <text x="332" y="210" class="mono" font-size="10.5" fill="#94a3b8">Periode rekor: {html.escape(cstats["longest_range"])}</text>

  <!-- Panel 3: 12-Month Contribution Bar Graph -->
  <rect x="600" y="48" width="276" height="178" rx="13" fill="#0b1120" fill-opacity="0.9" stroke="#1e293b" stroke-width="1.4" />
  <text x="618" y="74" class="sans" font-size="12" font-weight="700" fill="#00bbf9">TREN KONTRIBUSI 12 BULAN</text>
  <line x1="618" y1="199" x2="860" y2="199" stroke="#1e293b" stroke-width="1" />
  <g>
    {bars_joined}
  </g>
</svg>
"""


def build_languages_svg(astats: dict, updated_wib: str) -> str:
    langs: dict[str, int] = astats["languages"]
    total_bytes = sum(langs.values()) or 1
    sorted_langs = sorted(langs.items(), key=lambda kv: kv[1], reverse=True)[:8]
    num_rows = max(3, (len(sorted_langs) + 1) // 2)
    footer_y = 92 + num_rows * 30
    svg_h = footer_y + 48

    # Stacked horizontal bar (x=28..872, width=844)
    bar_x = 28.0
    bar_total_w = 844.0
    segments_svg = []
    cur_x = bar_x
    for idx, (lname, bval) in enumerate(sorted_langs):
        pct = bval / total_bytes
        w = max(8.0, round(pct * bar_total_w, 1))
        if idx == len(sorted_langs) - 1:
            w = max(8.0, round((bar_x + bar_total_w) - cur_x, 1))
        col = LANG_COLORS.get(lname, "#38bdf8")
        segments_svg.append(f'<rect x="{cur_x:.1f}" y="52" width="{w:.1f}" height="14" fill="{col}" />')
        cur_x += w

    # 2 columns x 3 rows
    items_svg = []
    for idx, (lname, bval) in enumerate(sorted_langs):
        pct = (bval / total_bytes) * 100.0
        col = LANG_COLORS.get(lname, "#38bdf8")
        col_idx = idx % 2
        row_idx = idx // 2
        ix = 34 if col_idx == 0 else 466
        iy = 98 + row_idx * 30
        mini_w = max(8.0, round((pct / 100.0) * 170.0, 1))
        items_svg.append(
            f'<circle cx="{ix + 6}" cy="{iy - 4}" r="5.5" fill="{col}" />'
            f'<text x="{ix + 20}" y="{iy}" class="sans" font-size="13.5" font-weight="700" fill="#f8fafc">{html.escape(lname)}</text>'
            f'<rect x="{ix + 150}" y="{iy - 9}" width="170" height="8" rx="4" fill="#1e293b" />'
            f'<rect x="{ix + 150}" y="{iy - 9}" width="{mini_w:.1f}" height="8" rx="4" fill="{col}" />'
            f'<text x="{ix + 396}" y="{iy}" text-anchor="end" class="mono" font-size="12.5" font-weight="700" fill="{col}">{pct:.1f}%</text>'
        )

    scope_label = (
        f"Public + Private Repos ({astats['repo_count_scanned']} repos)"
        if HAS_PRIVATE_TOKEN
        else f"Public + Collab Repos ({astats['repo_count_scanned']} repos)"
    )

    if HAS_PRIVATE_TOKEN:
        footer_note = "✔ Termasuk persentase bahasa dari repositori Private (tanpa menampilkan nama/isi kode private)."
    else:
        footer_note = "🔒 Active Private Mobile Stack: Kotlin • Jetpack Compose • Room (Rupeta Android — kode & ukuran byte tetap private)"

    segs_joined = "\n    ".join(segments_svg)
    items_joined = "\n  ".join(items_svg)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 {svg_h}" width="900" height="{svg_h}" role="img" aria-label="Dasril Al Rafi Most Used Languages">
  <defs>
    <linearGradient id="lBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#070b14" />
      <stop offset="50%" stop-color="#0f172a" />
      <stop offset="100%" stop-color="#191030" />
    </linearGradient>
    <linearGradient id="lBorder" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#00bbf9">
        <animate attributeName="stop-color" values="#00bbf9;#00f5d4;#9b5de5;#f15bb5;#00bbf9" dur="6s" repeatCount="indefinite" />
      </stop>
      <stop offset="100%" stop-color="#00f5d4">
        <animate attributeName="stop-color" values="#00f5d4;#9b5de5;#f15bb5;#00bbf9;#00f5d4" dur="6s" repeatCount="indefinite" />
      </stop>
    </linearGradient>
    <clipPath id="barClip">
      <rect x="28" y="52" width="844" height="14" rx="7" />
    </clipPath>
    <style><![CDATA[
      .sans {{ font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, Helvetica, Arial, sans-serif; }}
      .mono {{ font-family: 'JetBrains Mono', 'Fira Code', Consolas, 'Courier New', monospace; }}
    ]]></style>
  </defs>

  <rect x="3" y="3" width="894" height="{svg_h - 6}" rx="18" fill="url(#lBg)" stroke="url(#lBorder)" stroke-width="2.2" />

  <text x="28" y="34" class="sans" font-size="15" font-weight="800" fill="#00f5d4">🛠️ BAHASA PEMROGRAMAN YANG PALING SERING DIGUNAKAN</text>
  <text x="872" y="33" text-anchor="end" class="mono" font-size="10.5" fill="#94a3b8">{html.escape(scope_label)}</text>

  <rect x="28" y="52" width="844" height="14" rx="7" fill="#1e293b" />
  <g clip-path="url(#barClip)">
    {segs_joined}
  </g>

  {items_joined}

  <rect x="28" y="{footer_y}" width="844" height="32" rx="9" fill="#13112e" stroke="#7f52ff" stroke-width="1.2" />
  <text x="450" y="{footer_y + 20}" text-anchor="middle" class="sans" font-size="11.5" font-weight="600" fill="#d8b4fe">{html.escape(footer_note)}</text>
</svg>
"""


def main() -> None:
    now_wib = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=7)
    updated_wib = now_wib.strftime("%d %b %Y, %H:%M WIB")

    cstats = parse_contributions(USERNAME)
    astats = collect_api_stats(USERNAME, GITHUB_TOKEN)

    sync_3d_contrib_total(cstats["total"], astats["languages"])

    os.makedirs("assets", exist_ok=True)
    with open("assets/github-stats-live.svg", "w", encoding="utf-8") as f:
        f.write(build_stats_svg(cstats, astats, updated_wib))
    with open("assets/top-languages-live.svg", "w", encoding="utf-8") as f:
        f.write(build_languages_svg(astats, updated_wib))

    print(
        f"Generated live stats SVGs: total={cstats['total']}, "
        f"streak={cstats['current_streak']}, langs={list(astats['languages'].keys())}"
    )


if __name__ == "__main__":
    main()
