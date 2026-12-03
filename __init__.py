import json

from bs4 import BeautifulSoup
from flask import Blueprint, render_template, request

from CTFd.models import Challenges
from CTFd.plugins.LuaUtils import (
    ConfigPanel,
    _LuaAsset,
    extend_page,
    insert,
    patch_html,
    run_after_route,
)
from CTFd.utils import get_config, set_config
from CTFd.utils.challenges import get_solve_ids_for_user_id
from CTFd.utils.decorators import admins_only
from CTFd.utils.logging import log
from CTFd.utils.modules import get_accessible_module_ids
from CTFd.utils.user import authed, get_current_user, is_admin

# CTFd only configures handlers for its own loggers; like the other plugins
# log through the "registrations" logger (stdout + registrations.log)
LOGGER = "registrations"

# config keys (toggled through LuaUtils' /admin/LuaUtils/config/<key>)
CONFIG_ENABLED = "challengeseries_enabled"
CONFIG_ICON = "challengeseries_icon"

challengeSeries = Blueprint(
    "challengeSeries",
    __name__,
    template_folder="templates",
    static_folder="staticAssets",
)


ORDINALS = dict(
    enumerate(
        [
            "first",
            "second",
            "third",
            "fourth",
            "fifth",
            "sixth",
            "seventh",
            "eighth",
            "ninth",
            "tenth",
            "eleventh",
            "twelfth",
        ],
        start=1,
    )
)
CARDINALS = dict(
    enumerate(
        [
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
        ],
        start=2,
    )
)


# ---------------------------------------------------------------- helpers


def _enabled(key):
    return bool(get_config(key))


def _prerequisites(challenge, all_ids):
    reqs = (challenge.requirements or {}).get("prerequisites", []) or []
    return set(reqs).intersection(all_ids)


def build_series():
    """
    Returns {challenge_id: chain} for every series member, where chain is the
    ordered list of Challenges objects of the series the challenge belongs to.

    Series are built automatically from the existing requirements. A
    challenge may require several challenges, e.g. the whole series so far
    plus other, already solved challenges:

        A: []   B: [A, x, y]   C: [A, B, x, y]   D: [A, B, C, x, y]

    The predecessor is the prerequisite that is deepest in the prerequisite
    graph (B for C, C for D): everything else it requires lies before it.
    Ties (A vs x, y for B) prefer the same category, then the prerequisite
    the fewest challenges depend on, then the most recently created one.
    """
    every = {c.id: c for c in Challenges.query.all()}
    all_ids = set(every)
    prereqs = {
        cid: _prerequisites(chal, all_ids) - {cid} for cid, chal in every.items()
    }

    dependents = {cid: 0 for cid in every}
    for before in prereqs.values():
        for b in before:
            dependents[b] += 1

    depth = {}

    def get_depth(cid, visiting=frozenset()):
        """length of the longest prerequisite path behind cid (cycle safe)"""
        if cid in depth:
            return depth[cid]
        if cid in visiting:
            return 0
        visiting = visiting | {cid}
        d = max((get_depth(b, visiting) + 1 for b in prereqs[cid]), default=0)
        depth[cid] = d
        return d

    pred = {}
    for cid, before in prereqs.items():
        if not before:
            continue
        category = every[cid].category
        pred[cid] = max(
            before,
            key=lambda b: (
                get_depth(b),
                every[b].category == category,
                -dependents[b],
                b,
            ),
        )
    if not pred:
        return {}

    chals = {cid: every[cid] for cid in set(pred) | set(pred.values())}
    succ = {cid: [] for cid in chals}
    for cid, before in pred.items():
        succ[before].append(cid)
    for cid in succ:
        succ[cid].sort(key=lambda i: (chals[i].position or 0, i))

    series = {}
    for cid in chals:
        # walk back to the start of the series
        back = [cid]
        seen = {cid}
        while back[-1] in pred and pred[back[-1]] not in seen:
            back.append(pred[back[-1]])
            seen.add(back[-1])
        chain = list(reversed(back))
        # walk forward from the challenge itself (so branches still contain it)
        cur = cid
        while succ.get(cur):
            nxt = next((s for s in succ[cur] if s not in seen), None)
            if nxt is None:
                break
            chain.append(nxt)
            seen.add(nxt)
            cur = nxt
        series[cid] = [chals[i] for i in chain]
    return series


def _user_solves():
    if authed():
        return get_solve_ids_for_user_id(user_id=get_current_user().id)
    return set()


def _is_locked(challenge, solves, all_ids):
    return not solves >= _prerequisites(challenge, all_ids)


def _all_challenge_ids():
    return {c.id for c in Challenges.query.with_entities(Challenges.id).all()}


def prepend_by_class(css_class, html):
    """
    LuaUtils.extend_page operation: prepend html to every element with the
    class. Unlike LuaUtils.insert (CSS selectors via soupsieve) this also finds
    elements inside <template> tags, where Alpine's x-for renders the board
    buttons; soupsieve skips template contents per the HTML spec.
    """

    def operation(soup):
        targets = soup.find_all(class_=css_class)
        if not targets:
            log(
                LOGGER,
                "[{date}] {ip} - [challengeSeries] no .{css_class} found on page",
                css_class=css_class,
            )
        for element in targets:
            for node in reversed(list(BeautifulSoup(html, "html.parser").contents)):
                element.insert(0, node)

    return operation


def _unwrap(result):
    """Get the JSON body of a view result (Response, dict or (body, status))"""
    if isinstance(result, tuple):
        result = result[0]
    if hasattr(result, "get_json"):
        return result.get_json(silent=True)
    if isinstance(result, dict):
        return result
    return None


def _rewrap(result, body):
    """Write a modified body back into the view result, keeping its type"""
    if isinstance(result, tuple):
        return (_rewrap(result[0], body),) + tuple(result[1:])
    if hasattr(result, "set_data"):
        result.set_data(json.dumps(body))
        return result
    return body


# ---------------------------------------------------------------- plugin


def load(app):
    # system and icons are on by default
    for key in (CONFIG_ENABLED, CONFIG_ICON):
        if get_config(key) is None:
            set_config(key, "true")

    assets = _LuaAsset("challengeSeries")
    app.jinja_env.globals.update(challengeseries_assets=assets)
    app.register_blueprint(challengeSeries, url_prefix="/challengeseries")

    # ------------------------------------------------------------ config page

    @app.route("/admin/challengeseries")
    @admins_only
    def challengeseries_config():
        def state(key):
            return "enabled" if _enabled(key) else "disabled"

        configs = [
            ConfigPanel(
                "Challenge Series",
                "Enables building challenge series globally. Challenges chained "
                "through their requirements (prerequisites) form a series: shows "
                "the series info text below the challenge description and the "
                "series data on the challenge board.",
                state(CONFIG_ENABLED),
                CONFIG_ENABLED,
            ),
            ConfigPanel(
                "Series Icons",
                "Shows a series icon (with position) in the upper right corner of "
                "series challenges on the challenge board, and shows still locked "
                "series challenges with a lock icon instead of hiding them.",
                state(CONFIG_ICON),
                CONFIG_ICON,
            ),
        ]
        return render_template("challengeseries_config.html", configs=configs)

    # ------------------------------------------------------------ info text

    def add_series_info(res, challenge_id):
        if request.method != "GET" or not _enabled(CONFIG_ENABLED):
            return None
        result = res[0]
        body = _unwrap(result)
        data = (body or {}).get("data")
        if not body or not body.get("success") or not isinstance(data, dict):
            return None
        if "view" not in data:  # anonymized/locked challenge
            return None

        try:
            chain = build_series().get(int(challenge_id))
        except (TypeError, ValueError):
            return None
        if not chain or len(chain) < 2:
            return None

        ids = [c.id for c in chain]
        position = ids.index(int(challenge_id)) + 1
        next_chal = chain[position] if position < len(chain) else None

        info = render_template(
            "challengeseries_info.html",
            position=position,
            total=len(chain),
            points=sum(c.value or 0 for c in chain),
            next_challenge=next_chal,
            ordinals=ORDINALS,
            cardinals=CARDINALS,
        )
        log(
            LOGGER,
            "[{date}] {ip} - [challengeSeries] user {id} opened challenge "
            "{challenge_id} ({position}/{total} of series)",
            challenge_id=challenge_id,
            position=position,
            total=len(chain),
        )
        data["view"] = patch_html(
            data["view"], [insert("after", ".challenge-desc", info)]
        )
        return _rewrap(result, body)

    run_after_route(app, "api.challenges_challenge", add_series_info)

    # ------------------------------------------------------------ board data

    def add_series_to_list(res, *args, **kwargs):
        if request.method != "GET" or not _enabled(CONFIG_ENABLED):
            return None
        result = res[0]
        body = _unwrap(result)
        if (
            not body
            or not body.get("success")
            or not isinstance(body.get("data"), list)
        ):
            return None

        series = build_series()
        if not series:
            return None

        admin_view = is_admin() and request.args.get("view") == "admin"
        solves = _user_solves()
        all_ids = _all_challenge_ids()
        entries = {entry.get("id"): entry for entry in body["data"]}

        user = get_current_user() if authed() else None
        accessible_modules = None if admin_view else get_accessible_module_ids(user)

        for cid, chain in series.items():
            if len(chain) < 2:
                continue
            chal = next(c for c in chain if c.id == cid)
            locked = not admin_view and _is_locked(chal, solves, all_ids)
            info = {
                "position": [c.id for c in chain].index(cid) + 1,
                "total": len(chain),
                "locked": locked,
            }
            if cid in entries:
                entries[cid]["series"] = info
                continue

            # Locked series challenges with "Hidden" behaviour are dropped by
            # core. Show them as locked (like the "Preview" behaviour) so the
            # board can render the lock icon.
            if (
                not locked
                or not _enabled(CONFIG_ICON)
                or chal.state != "visible"
                or (
                    chal.module_id is not None
                    and accessible_modules is not None
                    and chal.module_id not in accessible_modules
                )
            ):
                continue
            body["data"].append(
                {
                    "id": chal.id,
                    "type": "hidden",
                    "name": chal.name,
                    "value": chal.value,
                    "position": chal.position,
                    "solves": None,
                    "solved_by_me": False,
                    "category": chal.category,
                    "tags": [{"value": t.value} for t in chal.tags],
                    "template": "",
                    "script": "",
                    "series": info,
                }
            )

        return _rewrap(result, body)

    run_after_route(app, "api.challenges_challenge_list", add_series_to_list)

    # ------------------------------------------------------------ board icons

    def board_operations(**kwargs):
        if not _enabled(CONFIG_ENABLED):
            return None
        ops = [
            insert(
                "append",
                "body",
                str(assets.js("assets/js/board.js")),
            )
        ]
        if _enabled(CONFIG_ICON):
            ops.append(
                prepend_by_class(
                    "challenge-button", render_template("challengeseries_badge.html")
                )
            )
        return ops

    extend_page(app, "challenges.listing", board_operations)
