"""Attach national IDs to the names banks write.

Evidence is used in a fixed order and every decision keeps its method, so a
reader can always ask "why does this row carry this ID?":

  given         the bank wrote the ID in the row
  manual        a person decided it in config/manual/overrides.csv
  file          the name is in the legal-entities sheet of the same file
  same_as_group the customer is the head of its own group and the group has an ID
  bank          the name is in another quarter's file of the same bank
  global        the name is in some other bank's file, and points to one ID only
  *_reordered   same words in another order
  *_fuzzy       close spelling; kept as a suggestion until a person confirms it
  none          no evidence; the row gets a name-based placeholder ('N:...')

Nothing here invents an ID. An ambiguous name stays unresolved and is listed
for review with its candidates.
"""
from __future__ import annotations

import csv
import hashlib
import os
from collections import Counter, defaultdict
from difflib import SequenceMatcher

import pandas as pd

from .ids import parse_nid
from .privacy import LETTERS_ONLY
from .textnorm import clean_text, name_key, name_keys, strip_legal_forms, tight_key, trigrams, _PAREN

FUZZY_ACCEPT = 0.92     # suggestion shown as a provisional match
FUZZY_SHOW = 0.75       # weaker candidates are only listed in the review form
FUZZY_MARGIN = 0.04
FUZZY_MIN_DICE = 0.55   # share of trigrams two names need in common before their spelling is compared
FUZZY_SHORTLIST = 400   # safety valve for very generic names; real names stay far below it
DOMINANT_SHARE = 0.8
EXACT = {"given", "manual", "file", "same_as_group", "bank", "global",
         "file_reordered", "bank_reordered", "global_reordered", "group_head"}


def sorted_key(value) -> str:
    tokens = [tight_key(t) for t in _PAREN.sub(" ", strip_legal_forms(value)).split()]
    tokens = sorted(t for t in tokens if t)
    return "|".join(tokens) if len(tokens) > 1 else ""


def placeholder(value) -> str:
    return "N:" + hashlib.sha1(name_key(value).encode("utf-8")).hexdigest()[:12].translate(LETTERS_ONLY)


class NameIndex:
    """name -> candidate IDs, for one scope (a file, a bank, or everything)."""

    def __init__(self):
        self.exact: dict[str, Counter] = defaultdict(Counter)
        self.reordered: dict[str, Counter] = defaultdict(Counter)
        self._tri: dict[str, set] | None = None

    def add(self, name, nid: str, weight: int = 1) -> None:
        for key in name_keys(name):
            if key:
                self.exact[key][nid] += weight
        sk = sorted_key(name)
        if sk:
            self.reordered[sk][nid] += weight
        self._tri = None

    def find(self, name) -> tuple[list[tuple[str, int]], str]:
        for key in name_keys(name):
            if key in self.exact:
                return self.exact[key].most_common(), "exact"
        sk = sorted_key(name)
        if sk and sk in self.reordered:
            return self.reordered[sk].most_common(), "reordered"
        return [], ""

    def _shortlist(self, q: str) -> list[tuple[float, str]]:
        """Indexed names that share enough trigrams with q: [(dice, key)], closest first.

        Every name above the threshold is kept, and ties are broken by the name itself,
        never by the order sets happen to iterate in. Two builds of the same files
        therefore compare the same candidates and reach the same answer.
        """
        if self._tri is None:
            self._tri = defaultdict(set)
            for key in self.exact:
                for t in trigrams(key):
                    self._tri[t].add(key)
        qt = trigrams(q)
        overlap: Counter = Counter()
        for t in qt:
            for key in self._tri.get(t, ()):
                overlap[key] += 1
        close = []
        for key, ov in overlap.items():
            dice = 2 * ov / (len(qt) + max(len(key) - 2, 1))
            if dice >= FUZZY_MIN_DICE:
                close.append((dice, key))
        close.sort(key=lambda c: (-c[0], c[1]))
        return close[:FUZZY_SHORTLIST]

    def fuzzy(self, name, limit: int = 3) -> list[tuple[str, float, str]]:
        """[(nid, score, matched key)] by spelling closeness, best first."""
        q = name_key(name)
        if len(q) < 5:
            return []
        scored = []
        for dice, key in self._shortlist(q):
            ratio = SequenceMatcher(None, q, key, autojunk=False).ratio()
            scored.append((min(dice, ratio) * 0.3 + max(dice, ratio) * 0.7, key))
        scored.sort(reverse=True)
        out, seen = [], set()
        for score, key in scored:
            nid = self.exact[key].most_common(1)[0][0]
            if nid not in seen:
                seen.add(nid)
                out.append((nid, round(score, 3), key))
            if len(out) >= limit:
                break
        return out


def _pick(cands: list[tuple[str, int]], prefer: str | None = None) -> tuple[str | None, bool]:
    """(nid, ambiguous). One candidate, a preferred one, or a clearly dominant one."""
    if not cands:
        return None, False
    if len(cands) == 1:
        return cands[0][0], False
    ids = [c[0] for c in cands]
    if prefer and prefer in ids:
        return prefer, False
    total = sum(w for _, w in cands)
    if cands[0][1] / total >= DOMINANT_SHARE:
        return cands[0][0], False
    return None, True


def load_overrides(path: str | None) -> dict:
    """{(role, bank_id or '', name key): nid or '' for 'reject every suggestion'}"""
    out = {}
    if not path or not os.path.exists(path):
        return out
    with open(path, encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            name = (row.get("name") or "").strip()
            if not name or name.startswith("#"):
                continue
            decision = (row.get("nid") or "").strip()
            nid = parse_nid(decision).value if decision else ""
            if decision and not nid:
                raise ValueError(f"overrides: {decision!r} is not a valid ID (row for {name!r})")
            out[((row.get("role") or "customer").strip(), (row.get("bank_id") or "").strip(), name_key(name))] = nid
    return out


def resolve(exp: pd.DataFrame, ent: pd.DataFrame, sums: pd.DataFrame,
            overrides: dict | None = None, log=print) -> dict:
    overrides = overrides or {}
    file_idx: dict[str, NameIndex] = defaultdict(NameIndex)
    bank_idx: dict[str, NameIndex] = defaultdict(NameIndex)
    world, group_world = NameIndex(), NameIndex()
    group_bank: dict[str, NameIndex] = defaultdict(NameIndex)
    facts: dict[str, dict] = {}

    def fact(nid, kind=None, ok=None):
        f = facts.setdefault(nid, dict(names=Counter(), kind=kind, ok=ok, reg_no=Counter(), reg_date=Counter(),
                                       reg_place=Counter(), banks=set(), periods=set(), roles=set(), listed=False))
        f["kind"], f["ok"] = f["kind"] or kind, ok if f["ok"] is None else f["ok"]
        return f

    # 1. Evidence: legal-entity sheets, rows that carry the customer's ID, and group heads.
    e = ent[ent["nid"].notna() & ent["name"].notna()]
    for fid, bank, period, nid, kind, ok, name, reg_no, reg_date, reg_place in zip(
            e["file_id"], e["bank_id"], e["period"], e["nid"], e["nid_kind"], e["nid_ok"],
            e["name"], e["reg_no"], e["reg_date_raw"], e["reg_place"]):
        file_idx[fid].add(name, nid)
        bank_idx[bank].add(name, nid)
        world.add(name, nid)
        f = fact(nid, kind, bool(ok))
        f["names"][name] += 3
        f["listed"] = True
        f["banks"].add(bank)
        f["periods"].add(period)
        for bucket, value in (("reg_no", reg_no), ("reg_date", reg_date), ("reg_place", reg_place)):
            if isinstance(value, str) and value not in ("0", "-"):
                f[bucket][value] += 1

    d = exp.drop_duplicates(["file_id", "customer_name", "customer_nid_given"])
    d = d[d["customer_nid_given"].notna() & d["customer_name"].notna()]
    for fid, bank, nid, kind, ok, name in zip(d["file_id"], d["bank_id"], d["customer_nid_given"],
                                              d["customer_nid_given_kind"], d["customer_nid_given_ok"], d["customer_name"]):
        file_idx[fid].add(name, nid)
        bank_idx[bank].add(name, nid)
        world.add(name, nid)
        fact(nid, kind, bool(ok))["names"][name] += 3

    pairs = pd.concat([
        exp[["bank_id", "group_name", "group_nid_given", "group_nid_given_kind", "group_nid_given_ok"]]
        .rename(columns={"group_nid_given": "nid", "group_nid_given_kind": "kind", "group_nid_given_ok": "ok"}),
        sums[["bank_id", "group_name", "group_nid", "group_nid_kind", "group_nid_ok"]]
        .rename(columns={"group_nid": "nid", "group_nid_kind": "kind", "group_nid_ok": "ok"}),
    ]).dropna(subset=["nid", "group_name"]).drop_duplicates(["bank_id", "group_name", "nid"])
    for bank, name, nid, kind, ok in zip(pairs["bank_id"], pairs["group_name"], pairs["nid"], pairs["kind"], pairs["ok"]):
        group_bank[bank].add(name, nid)
        group_world.add(name, nid)
        f = fact(nid, kind, bool(ok))
        f["names"][name] += 1
        f["roles"].add("group")

    # 2. Groups.
    gmap: dict[tuple, tuple] = {}
    gkeys = exp.drop_duplicates(["bank_id", "group_name", "group_nid_given"])[["bank_id", "group_name", "group_nid_given"]]
    for bank, name, given in zip(gkeys["bank_id"], gkeys["group_name"], gkeys["group_nid_given"]):
        given = given if isinstance(given, str) else None
        name = name if isinstance(name, str) else None
        gmap[(bank, name, given)] = _resolve_group(bank, name, given, overrides, group_bank, group_world, world)

    def group_of(bank, name, given):
        key = (bank, name if isinstance(name, str) else None, given if isinstance(given, str) else None)
        if key not in gmap:
            gmap[key] = _resolve_group(*key, overrides, group_bank, group_world, world)
        return gmap[key]

    sres = [group_of(b, n, g) for b, n, g in zip(sums["bank_id"], sums["group_name"], sums["group_nid"])]
    sums["group_id"] = pd.Series([r[0] for r in sres], dtype="object", index=sums.index)
    sums["group_method"] = pd.Series([r[1] for r in sres], dtype="object", index=sums.index)

    # 3. Customers.
    cmap: dict[tuple, tuple] = {}
    ckeys = exp.drop_duplicates(["file_id", "customer_name", "customer_nid_given", "group_name", "group_nid_given"])
    for fid, bank, name, given, gname, ggiven in zip(ckeys["file_id"], ckeys["bank_id"], ckeys["customer_name"],
                                                    ckeys["customer_nid_given"], ckeys["group_name"], ckeys["group_nid_given"]):
        given = given if isinstance(given, str) else None
        name = name if isinstance(name, str) else None
        gname = gname if isinstance(gname, str) else None
        ggiven = ggiven if isinstance(ggiven, str) else None
        gid = gmap[(bank, gname, ggiven)][0]
        cmap[(fid, name, given, gname, ggiven)] = _resolve_customer(
            fid, bank, name, given, gname, gid, overrides, file_idx, bank_idx, world, group_world)

    # 4. Write the decisions back onto the rows.
    gres = [gmap[(b, n if isinstance(n, str) else None, g if isinstance(g, str) else None)]
            for b, n, g in zip(exp["bank_id"], exp["group_name"], exp["group_nid_given"])]
    exp["group_id"] = pd.Series([r[0] for r in gres], dtype="object", index=exp.index)
    exp["group_method"] = pd.Series([r[1] for r in gres], dtype="object", index=exp.index)
    cres = [cmap[(f, n if isinstance(n, str) else None, c if isinstance(c, str) else None,
                  gn if isinstance(gn, str) else None, gg if isinstance(gg, str) else None)]
            for f, n, c, gn, gg in zip(exp["file_id"], exp["customer_name"], exp["customer_nid_given"],
                                       exp["group_name"], exp["group_nid_given"])]
    exp["customer_id"] = pd.Series([r[0] for r in cres], dtype="object", index=exp.index)
    exp["customer_method"] = pd.Series([r[1] for r in cres], dtype="object", index=exp.index)
    exp["customer_score"] = [r[2] for r in cres]
    exp["customer_candidates"] = pd.Series([r[3] for r in cres], dtype="object", index=exp.index)

    for nid, bank, period in zip(exp["customer_id"], exp["bank_id"], exp["period"]):
        if nid in facts:
            f = facts[nid]
            f["roles"].add("borrower")
            f["banks"].add(bank)
            f["periods"].add(period)
    log(f"  resolve: {len(gmap)} group labels, {len(cmap)} customer labels, {len(facts)} known IDs")
    return dict(exposures=exp, group_totals=sums, facts=facts)


def _resolve_group(bank, name, given, overrides, group_bank, group_world, world):
    if given:
        return given, "given"
    if not name:
        return "N:unnamed", "none"
    key = name_key(name)
    for scope in (bank, ""):
        if ("group", scope, key) in overrides and overrides[("group", scope, key)]:
            return overrides[("group", scope, key)], "manual"
    for index, method in ((group_bank[bank], "bank"), (group_world, "global"), (world, "global")):
        cands, how = index.find(name)
        nid, _ = _pick(cands)
        if nid:
            return nid, method + ("_reordered" if how == "reordered" else "")
    return placeholder(name), "none"


def _resolve_customer(fid, bank, name, given, gname, gid, overrides, file_idx, bank_idx, world, group_world):
    """-> (id, method, score, 'nid:score; ...' candidates for the review form)"""
    if given:
        return given, "given", 1.0, ""
    if not name:
        return "N:unnamed", "none", 0.0, ""
    key = name_key(name)
    rejected = False
    for scope in (bank, ""):
        if ("customer", scope, key) in overrides:
            decided = overrides[("customer", scope, key)]
            if decided:
                return decided, "manual", 1.0, ""
            rejected = True
    real_gid = gid if gid and not gid.startswith("N:") else None
    ambiguous = []
    for index, method in ((file_idx[fid], "file"), (None, "same_as_group"), (bank_idx[bank], "bank"), (world, "global")):
        if index is None:
            if real_gid and gname and name_key(gname) == key:
                return real_gid, "same_as_group", 1.0, ""
            continue
        cands, how = index.find(name)
        nid, amb = _pick(cands, prefer=real_gid)
        if nid:
            return nid, method + ("_reordered" if how == "reordered" else ""), 1.0, ""
        if amb:
            ambiguous = cands
    cands, how = group_world.find(name)
    nid, amb = _pick(cands, prefer=real_gid)
    if nid and how == "exact":
        return nid, "group_head", 1.0, ""
    if ambiguous:
        return placeholder(name), "ambiguous", 0.0, "; ".join(f"{n}:x{w}" for n, w in ambiguous[:4])
    sugg = []
    for index, method in ((file_idx[fid], "file_fuzzy"), (bank_idx[bank], "bank_fuzzy"), (world, "global_fuzzy")):
        sugg = index.fuzzy(name)
        if sugg:
            best = sugg[0]
            gap = best[1] - sugg[1][1] if len(sugg) > 1 else 1.0
            listing = "; ".join(f"{n}:{s}" for n, s, _ in sugg)
            if not rejected and best[1] >= FUZZY_ACCEPT and gap >= FUZZY_MARGIN and method != "global_fuzzy":
                return best[0], method, best[1], listing
            if best[1] >= FUZZY_SHOW:
                return placeholder(name), "none", best[1], listing
    return placeholder(name), "none", 0.0, ""
