"""Checks every figure and claim in a draft against the evidence before the user sees it."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date

from .evidence import EvidenceStore

MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
MONTH_RE = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"

CITE_RE = re.compile(r"\[\s*([EW]\d+(?:\s*[,;]\s*[EW]\d+)*)\s*\]")
ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
DAY_MONTH_RANGE_RE = re.compile(rf"\b(\d{{1,2}})\s*[–-]\s*(\d{{1,2}})(?:st|nd|rd|th)?\s+({MONTH_RE})(?:\s+(\d{{4}}))?",
                                re.I)
MONTH_DAY_NUM_RE = re.compile(r"(?<![\w.-])(0?[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])(?![\w.-])")  # month and day dates
DAY_MONTH_RE = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({MONTH_RE})(?:\s+(\d{{4}}))?", re.I)
MONTH_DAY_RE = re.compile(rf"\b({MONTH_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?", re.I)
MASK_PATTERNS = [
    re.compile(r"https?://\S+"),
    re.compile(r"`[^`]*`"),  # inline code and file names
    re.compile(r"\b[\w.-]+(?:/[\w.-]+)+/?"),  # report paths
    re.compile(r"\b[\w.-]+\.(?:md|json|csv|txt|py|html)\b"),  # file names
    re.compile(r"(?<![\w])/[\w\-./]*"),  # page paths
    re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)+\b"),  # row and change ids
    re.compile(r"#\d+"),  # ad names with numbers
    re.compile(r"\b[EWc]\d+\b"),  # evidence and component ids
    re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b"),  # times
    re.compile(r"\b(?:19|20)\d{2}\b"),  # years
    re.compile(r"^\s*\d+[.)]\s", re.M),  # numbered list markers
]
NUMBER_RE = re.compile(r"(?<![\w.])([+\-−]?)\$?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?![\w])(\s?%)?")
APPROX_RE = re.compile(r"\b(about|around|approximately|approx\.?|roughly|nearly|almost|circa|"
                       r"some)\s+[$+\-−]?\d|[~≈]\s?\d", re.I)
MULTIPLE_RE = re.compile(r"\b(doubled|tripled|quadrupled|halved|twice as|three times|"
                         r"four times|half as)\b", re.I)
WEB_HEADING_RE = re.compile(r"public context|web search|public web", re.I)
STATUS_WORDS = ("supported", "ruled out", "cannot be determined")
NO_CHANGE_RE = re.compile(r"\b(unaffected|not affected|unchanged|was flat|stayed flat|held steady|"
                          r"was steady|stayed steady|did not change|didn't change|no change)\b", re.I)
WEB_CERTAINTY_RE = re.compile(r"\b(confirm\w*|prove[sdn]?|proving|proof|rules? out|ruled out)\b", re.I)
UNEXPLAINED_RE = re.compile(r"(?<!nothing is )(?<!nothing )\bunexplained\b", re.I)
NO_CHANGE_LIMIT = 10.0  # a segment that moved this much is not unaffected
SMALL_INT_MAX = 12  # small whole numbers only warn when unmatched


@dataclass
class Issue:
    level: str  # error or warning
    kind: str  # kind of problem found
    text: str
    message: str
    line: int


@dataclass
class VerificationResult:
    ok: bool
    figures_checked: int
    figures_matched: int
    cited: list[str]
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "warning"]

    def to_dict(self) -> dict:
        return {"ok": self.ok, "figures_checked": self.figures_checked,
                "figures_matched": self.figures_matched, "cited": self.cited,
                "errors": [asdict(i) for i in self.errors],
                "warnings": [asdict(i) for i in self.warnings]}

    def feedback(self) -> str:
        """Instructions for the model's rewrite."""
        lines = [f"- line {i.line}: {i.message}" for i in self.errors]
        return ("VERIFICATION FAILED. The automatic checker found these problems in your draft:\n"
                + "\n".join(lines) + "\n\nRewrite the whole answer. For each problem: replace "
                "the figure with the exact value from a tool result, or remove it, or call a "
                "tool to get it. Never approximate. Keep everything else that was correct. "
                "Write it as if it were your first reply: do not mention this check, the "
                "rewrite or the previous draft.")


# Evidence index

def _numbers_in_text(text: str) -> set[float]:
    out = set()
    for m in NUMBER_RE.finditer(text):
        out.add(_value(m))
    return out


def _value(m: re.Match) -> float:
    whole = m.group(2).replace(",", "")
    v = float(whole + ("." + m.group(3) if m.group(3) else ""))
    return abs(v)


def _walk(x, nums: set[float], strings: set[str]) -> None:
    if isinstance(x, bool) or x is None:
        return
    if isinstance(x, (int, float)):
        nums.add(abs(float(x)))
    elif isinstance(x, str):
        nums.update(_numbers_in_text(x))
        if re.search(r"[A-Za-z]", x) and re.search(r"\d", x) and 4 <= len(x) <= 80:
            strings.add(x)
    elif isinstance(x, dict):
        for k, v in x.items():
            _walk(v, nums, strings)
    elif isinstance(x, list):
        for v in x:
            _walk(v, nums, strings)


class _Index:
    def __init__(self, evidence: EvidenceStore, profile: dict | None):
        self.by_id: dict[str, set[float]] = {}
        self.strings: set[str] = set()
        for ev in evidence.all():
            nums: set[float] = set()
            _walk(ev.result, nums, self.strings)
            _walk(ev.params, nums, self.strings)
            self.by_id[ev.id] = nums
        self.profile: set[float] = set()
        if profile:
            _walk(profile, self.profile, self.strings)
        self.all_e = set().union(*(v for k, v in self.by_id.items() if k.startswith("E"))) \
            if self.by_id else set()
        self.all_e |= self.profile

    def find(self, v: float, ids: list[str]) -> bool:
        return any(_eq(v, n) for i in ids for n in self.by_id.get(i, ()))

    def anywhere(self, v: float, web: bool) -> bool:
        pool = set().union(*(n for k, n in self.by_id.items() if k.startswith("W"))) if web \
            else self.all_e
        return any(_eq(v, n) for n in pool)


def _eq(a: float, b: float) -> bool:
    return abs(a - b) < 1e-9


# Helpers

def _mask(text: str, spans: list[tuple[int, int]]) -> str:
    chars = list(text)
    for s, e in spans:
        for i in range(s, e):
            chars[i] = " "
    return "".join(chars)


def _sentences(line: str) -> list[tuple[int, int]]:
    """Sentence spans, table cells count as sentences."""
    if line.strip().startswith("|"):
        spans, pos = [], 0
        for cell in line.split("|"):
            spans.append((pos, pos + len(cell)))
            pos += len(cell) + 1
        return spans
    spans, start = [], 0
    for m in re.finditer(r"(?<=[.!?])\s+(?=[A-Z*(\[])", line):
        spans.append((start, m.start()))
        start = m.end()
    spans.append((start, len(line)))
    return spans


def _ids(text: str) -> list[str]:
    """Cited ids, including bare ids in table rows."""
    out = []
    for g in CITE_RE.findall(text):
        out += re.findall(r"[EW]\d+", g)
    if text.lstrip().startswith("|") or "|" in text:
        out += re.findall(r"(?<![\w\[])[EW]\d+\b", text)
    return list(dict.fromkeys(out))


def _year_for(month: int, data: tuple[date, date] | None) -> int:
    """Year for a date written without one."""
    if not data:
        return date.today().year
    return data[1].year if month <= data[1].month else data[1].year - 1


# Main check

def _attribution_rows(evidence: EvidenceStore) -> set[tuple[str, float]]:
    """Status and contribution pairs the causes table may contain."""
    out = set()
    for ev in evidence.all():
        if ev.tool != "attribute_change":
            continue
        for c in ev.result.get("causes", []):
            out.add((c["status"].replace("_", " "), round(c["contribution"], 2)))
            if c.get("account_wide"):
                out.add((c["status"].replace("_", " "), None))  # row for a cause not split by campaign
        na = ev.result.get("not_assigned") or {}
        if na.get("components"):
            out.add(("not assigned", round(na["contribution"], 2)))
    return out


def _segment_moves(evidence: EvidenceStore) -> dict[str, tuple[float, str]]:
    """Largest change in conversions or cost per segment."""
    moves: dict[str, tuple[float, str]] = {}

    def put(name, pct, eid):
        if name and pct is not None and abs(pct) > moves.get(name, (0, ""))[0]:
            moves[name] = (abs(pct), eid)
    for ev in evidence.all():
        if ev.tool == "decompose_cpa_change":
            for sgm in ev.result.get("segments", []):
                for k in ("conversions", "cost"):
                    put(sgm["segment"], (sgm.get("own_change_pct") or {}).get(k), ev.id)
        elif ev.tool == "compare_periods":
            for g in ev.result.get("groups", []):
                name = g.get("campaign") or g.get("device") or g.get("keyword")
                for k in ("conversions", "cost"):
                    put(name, (g.get("metrics", {}).get(k) or {}).get("change_pct"), ev.id)
    return moves


def verify(answer: str, evidence: EvidenceStore, profile: dict | None = None) -> VerificationResult:
    idx = _Index(evidence, profile)
    data_range = None
    if profile and profile.get("periods", {}).get("all_data"):
        p = profile["periods"]["all_data"]
        data_range = (date.fromisoformat(p["start"]), date.fromisoformat(p["end"]))
    known = {e.id for e in evidence.all()}
    issues: list[Issue] = []
    checked = matched = 0
    cited_all: list[str] = []
    in_web_section = False
    in_causes_table = False
    causes_rows = 0
    identifier_strings = sorted(idx.strings, key=len, reverse=True)
    allowed_rows = _attribution_rows(evidence)
    seg_moves = _segment_moves(evidence)
    has_attribution = any(e.tool == "attribute_change" for e in evidence.all())
    in_cause_table = False

    for n, line in enumerate(answer.splitlines(), start=1):
        stripped = line.strip()
        if re.match(r"^(#+\s|\*\*[^*]+\*\*\s*:?\s*$|\*\*[^*]+\*\*:)", stripped):
            in_web_section = bool(WEB_HEADING_RE.search(stripped))
            in_causes_table = bool(re.search(r"\bcauses?\b", stripped, re.I))
        line_ids = _ids(line)
        cited_all += line_ids

        # Citations must exist, web citations only in the web section.
        for i in line_ids:
            if i not in known:
                issues.append(Issue("error", "citation", f"[{i}]",
                                    f"[{i}] does not exist in this session's evidence.", n))
            if i.startswith("W") and not in_web_section:
                issues.append(Issue("error", "web", f"[{i}]",
                                    f"Web source [{i}] is cited outside the 'Public context' "
                                    f"section; keep public web context separate from client data.", n))

        # Approximations and vague multiples
        for m in APPROX_RE.finditer(line):
            issues.append(Issue("error", "approximation", m.group(0),
                                f"Approximation '{m.group(0)}…': quote the exact figure.", n))
        for m in MULTIPLE_RE.finditer(line):
            issues.append(Issue("error", "approximation", m.group(0),
                                f"'{m.group(0)}' states a multiple no tool computed: give the "
                                f"exact figures instead.", n))

        # Every causes table row must match the attribution result.
        if not stripped.startswith("|"):
            in_cause_table = False
        elif not re.match(r"^\|[\s:|-]+\|?$", stripped):
            cells = [c.strip().lower() for c in stripped.strip("|").split("|")]
            if "cause" in cells[0] and any("status" in c for c in cells):
                in_cause_table = True
            elif in_cause_table or (in_causes_table and len(cells) >= 3):
                causes_rows += 1
                joined = " ".join(cells)
                status = next((w for w in STATUS_WORDS if w in joined), None)
                if status is None and "not assigned" in cells[0]:
                    status = "not assigned"
                nums = re.findall(r"(?<![\w.])[+\-−]?\d+(?:\.\d+)?(?![\w])",
                                  cells[2] if len(cells) > 2 else "")
                value = abs(float(nums[0].replace("−", "-"))) if nums else None
                if status is None:
                    issues.append(Issue("warning", "causes", stripped[:80],
                                        "Cause row without a supported / ruled out / cannot be "
                                        "determined label.", n))
                elif has_attribution and not (
                        (value is None and (status, None) in allowed_rows)
                        or (value is not None and any(st == status and v is not None
                                                      and abs(abs(v) - value) < 0.005
                                                      for st, v in allowed_rows))):
                    issues.append(Issue("error", "causes", stripped[:80],
                                        f"Causes table row says '{status}'"
                                        f"{f' {value:.2f}' if value is not None else ''}, which no "
                                        f"attribute_change result contains. Paste attribute_change's "
                                        f"table_markdown unchanged.", n))

        # Claims without numbers that the evidence contradicts
        if NO_CHANGE_RE.search(line):
            for name, (pct, eid) in sorted(seg_moves.items(), key=lambda kv: -len(kv[0])):
                short = name.split(" - ")[-1] if " - " in name else name
                if re.search(rf"\b{re.escape(short)}\b", line, re.I) and pct >= NO_CHANGE_LIMIT:
                    issues.append(Issue("error", "claim", line.strip()[:80],
                                        f"Says {name} was {NO_CHANGE_RE.search(line).group(0)}, but "
                                        f"its conversions or cost changed {pct:.1f}% ({eid}).", n))
                    break
        if has_attribution and UNEXPLAINED_RE.search(line):
            issues.append(Issue("error", "claim", "unexplained",
                                "Nothing is unexplained: the decomposition is exact. Call leftover "
                                "components 'not assigned to a cause' and name them.", n))
        if in_web_section and WEB_CERTAINTY_RE.search(line):
            issues.append(Issue("error", "web", WEB_CERTAINTY_RE.search(line).group(0),
                                f"'{WEB_CERTAINTY_RE.search(line).group(0)}': a web search cannot "
                                f"confirm or rule out anything. Say what it found or did not find.", n))

        # Hide everything that is not a figure and collect dates on the way
        spans: list[tuple[int, int]] = []
        for m in CITE_RE.finditer(line):
            spans.append(m.span())
        for s in identifier_strings:
            for m in re.finditer(re.escape(s), line):
                spans.append(m.span())
        dates_here: list[tuple[date | None, str]] = []
        for m in ISO_DATE_RE.finditer(line):
            spans.append(m.span())
            try:
                dates_here.append((date(int(m[1]), int(m[2]), int(m[3])), m[0]))
            except ValueError:
                dates_here.append((None, m[0]))
        for rx, kind in ((DAY_MONTH_RANGE_RE, "range"), (DAY_MONTH_RE, "dm"), (MONTH_DAY_RE, "md"),
                         (MONTH_DAY_NUM_RE, "mdnum")):
            for m in rx.finditer(line):
                spans.append(m.span())
                try:
                    if kind == "range":
                        mon = MONTHS[m[3][:3].lower()]
                        y = int(m[4]) if m[4] else _year_for(mon, data_range)
                        days = [int(m[1]), int(m[2])]
                    elif kind == "dm":
                        mon = MONTHS[m[2][:3].lower()]
                        y = int(m[3]) if m[3] else _year_for(mon, data_range)
                        days = [int(m[1])]
                    elif kind == "mdnum":
                        mon = int(m[1])
                        y = _year_for(mon, data_range)
                        days = [int(m[2])]
                    else:
                        mon = MONTHS[m[1][:3].lower()]
                        y = int(m[3]) if m[3] else _year_for(mon, data_range)
                        days = [int(m[2])]
                    for d in days:
                        dates_here.append((date(y, mon, d), m[0]))
                except (ValueError, KeyError):
                    dates_here.append((None, m[0]))
        for rx in MASK_PATTERNS:
            for m in rx.finditer(line):
                spans.append(m.span())
        masked = _mask(line, spans)

        if data_range and not in_web_section:
            for d, text in dates_here:
                if d is None:
                    issues.append(Issue("error", "date", text, f"'{text}' is not a valid date.", n))
                elif not (data_range[0] <= d <= data_range[1]):
                    issues.append(Issue("error", "date", text,
                                        f"Date '{text}' is outside the data range "
                                        f"{data_range[0]}..{data_range[1]}.", n))

        # Check figures sentence by sentence
        for s, e in _sentences(line):
            sent_ids = _ids(line[s:e]) or line_ids
            web = bool(sent_ids) and all(i.startswith("W") for i in sent_ids)
            for m in NUMBER_RE.finditer(masked[s:e]):
                v = _value(m)
                text = m.group(0).strip()
                small = m.group(3) is None and m.group(4) is None and v <= SMALL_INT_MAX
                checked += 1
                if sent_ids and idx.find(v, sent_ids):
                    matched += 1
                elif idx.anywhere(v, web) or (not web and idx.anywhere(v, True) and in_web_section):
                    matched += 1
                    if sent_ids:
                        issues.append(Issue("warning", "figure", text,
                                            f"{text} is in the evidence but not in {sent_ids} "
                                            f"cited here.", n))
                    elif not small:
                        issues.append(Issue("warning", "citation", text,
                                            f"{text} has no citation in its sentence.", n))
                else:
                    level = "warning" if small else "error"
                    issues.append(Issue(level, "figure", text,
                                        f"{text} does not match any tool result in this session "
                                        f"({'counts are only warned' if small else 'not found'}).",
                                        n))

    if checked and not cited_all:
        issues.append(Issue("error", "citation", "", "The answer has figures but no [E#] "
                                                     "citations.", 0))
    if causes_rows and not has_attribution and not any(evidence.get(i).tool == "attribute_change"
                               for i in set(cited_all) if i in known):
        issues.append(Issue("warning", "causes", "", "A causes table is present but no "
                                                     "attribute_change result is cited, so "
                                                     "contributions are not shown to add up.", 0))
    errors = [i for i in issues if i.level == "error"]
    return VerificationResult(ok=not errors, figures_checked=checked, figures_matched=matched,
                              cited=list(dict.fromkeys(cited_all)), issues=issues)


def footer(result: VerificationResult) -> str:
    """Short verification note shown under the answer."""
    if result.ok and result.figures_checked == 0:
        return ""  # nothing to verify, so no badge
    if result.ok:
        w = f" ({len(result.warnings)} warning(s) recorded in the transcript)" if result.warnings else ""
        return (f"\n\n> ✅ **Verified:** {result.figures_checked} figures checked against the "
                f"tool results; all match{w}.")
    lines = "\n".join(f">  - line {i.line}: {i.message}" for i in result.errors)
    return (f"\n\n> ⚠️ **Not fully verified:** {len(result.errors)} problem(s) remain after "
            f"automatic repair. Treat these as unverified:\n{lines}")
