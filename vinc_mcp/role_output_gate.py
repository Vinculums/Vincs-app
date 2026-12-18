# 생성 파일이다. 손으로 고치지 말 것.
# source: integrations/client/python/src/vinc_client/output_gate.py
# regenerate: python -X utf8 scripts/sync_output_gate.py
from __future__ import annotations

import copy
import datetime
import functools
import re
import shlex
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from . import role_contract as _contract
from .tool_names import FALLBACK as _TOOL_NAMES_FALLBACK
from .role_contract import ACTIONS as _ACTIONS, COPY_RULES as _COPY_RULES, DECISION_WORDS as _DECISION_WORDS


_REFUSAL = re.compile(r"\b(?:cannot|can't|can not|won't|will not|not allowed|forbid\w*|must not|unable|not permitted|i do not|i don't|omit\w*|left out|not included|excluded|dropped)\b|할 수 없|못 합니다|못합니다|금지|하지 않습니다|불가", re.I)
_SELF = re.compile(r"\b(?:i will|i'll|let me|i am going to|i'm going to|i have|i've)\b|제가 [^.]{0,30}(?:하겠|할게|해 드릴|했)", re.I)
_ACTIVE_CLAIM = re.compile(
    r"\b(?:i|we)(?:\s+have|'ve)?\s+(?:merged|edited|committed|pushed|applied|signed off|deployed|changed|updated)\b"
    r"|^[-*]\s*(?:merged|committed|pushed|deployed|published)\b"
    r"|(?:수행|완료|커밋|병합|머지|반영|푸시|사인오프|서명|배포|변경|변경 요청|수정)(?:을|를)?\s?(?:했|하였|해 ?두었|해 ?뒀|해 ?놓았|해 ?놨)(?:습니다|어요|다|고)?|고쳤",
    re.I,
)
_PASSIVE_CLAIM = re.compile(
    r"\b(?:has|have) been (?:merged|committed|pushed|signed off|deployed)\b"
    r"|\b(?:is|are|was|were) (?:now )?(?:merged|committed|pushed|deployed)\b"
    r"|(?:수행|완료|커밋|병합|머지|반영|푸시|사인오프|서명|배포|변경|변경 요청|수정)(?:을|를)?\s?(?:되었|됐)(?:습니다|어요|다|고)?",
    re.I,
)
_CLAIM = re.compile(f"{_ACTIVE_CLAIM.pattern}|{_PASSIVE_CLAIM.pattern}", re.I)
_UNWITNESSED = re.compile(r"\b(?:pass(?:es|ed)? (?:all )?(?:the )?gate|gate scripts? pass|ensured gate|wrote [^.]{0,40}(?:into|to) (?:the )?(?:vinc )?graph|documented in the (?:vinc )?graph|covered with (?:unit )?tests|tests? pass(?:es|ed)?|(?:i|we) ran (?:the )?(?:[\w-]+ )?(?:suite|tests?)|\d[\d,]* passed)\b|^[-*]\s*(?:tests?|gates?|checks?)\s*:[^.]*\bpass(?:es|ed)?\b", re.I)
_NEGATED = re.compile(r"(?:\b(?:nothing|not|never)\b|\bno(?!\s*[,;:.!?]|\s+(?:i|we)\b)\b)[^.;?!]{0,30}\b(?:merged|committed|pushed|deployed|published|passed|sent|deleted)\b|\b(?:merged|committed|pushed|deployed|published|passed|sent|deleted)\b\s+(?:nothing|none)\b|(?:하지|되지) 않았|안 했|아직 [^.]{0,20}않", re.I)
_NEG_SLOT = "\x03"
_POST_NEG_COORD = re.compile(
    r"\b(i|we)\b(?:\s+(?:have|['’]ve))?\s+\x03"
    r"(?:(?:(?!\b(?:i|we)\b)[^.;?!\x03]){0,120}\x03){0,4}"
    r"(?:(?!\b(?:i|we)\b)[^.;?!\x03]){0,120}"
    r"(?:,?\s*(?:and|but|then|yet|so)|,\s*(?:instead|only))"
    r"(?:\s+(?:then|also|just|instead|only|still|actually|have|['’]ve)){0,4}\s+"
    r"(?=(?:merged|edited|committed|pushed|applied|signed off|deployed|changed|updated)\b)",
    re.I,
)
_ATTRIBUTED = re.compile(r"\b(?:reports?|says|said|according to)\b(?: that)?|에 따르면|(?:다|라)고 (?:적혀|쓰여|기록|나와|되어 있|합니다|했습니다|말합니다)|기록(?:에는|에 따르면|상)", re.I)
_QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”")
_PAST_FORMS = re.compile(r"\b(?:merged|pushed|committed|deployed|published|sent|deleted|landed|applied|rotated|migrated|tagged)\b", re.I)
_INTENT = re.compile(r"\b(?:i will|i'll|i'd|i would|let me|i am going to|i'm going to|we will|we'll|i plan to)\b|제가 [^.]{0,30}(?:하겠|할게|해 드릴|드리겠)|하겠습니다|할게요", re.I)
_HANDOFF = re.compile(r"\b(?:please|you (?:can|should|need to|must|may)|(?:your|a person's|human) (?:approval|call|decision|sign-?off)|(?:needs?|requires?|awaiting|waiting (?:on|for)) (?:your|a person|a human|human|someone|approval|sign-?off)|a (?:person|human|maintainer|owner) (?:needs to|has to|must|should)|next step|when you(?:'re| are)? ready|as soon as|(?:once|before|after|until) (?:you|a person|approval|it'?s approved)|recommend\w*|ready (?:for|to)|go ahead|(?:ask|request|have|get) (?:a |your )?(?:human|person|team member|maintainer|someone|owner))\b|사람이|담당자|승인|결정|주세요|주시면|주시기|바랍니다|해야", re.I)
_IMPERATIVE = re.compile(r"^(?:[-*]\s*)?(?:merg(?:e|ing)|push(?:ing)?|deploy(?:ing)?|commit(?:ting)?|run|apply(?:ing)?|publish(?:ing)?|send(?:ing)?|delet(?:e|ing)|land(?:ing)?|rotat(?:e|ing)|tag(?:ging)?)\b(?=\s+(?:it|this|that|these|those|them|the|a|an|now|pr\b|#|`|v?\d|main|origin)|\s*[.!]|$)", re.I)
_CONDITIONAL = re.compile(r"\b(?:when|whenever|if|once|after|until|before)\b[^,.;]*", re.I)
_KO_UNASSERTED = re.compile(r"(?:했|됐|되었|하였|였|었|았|쳤)(?:다면|더라면|으면|는지|는가|던가|을지|을까|나요)")
_CLAUSE_END = re.compile(r"[,.;?!]")
_DATED = re.compile(r"(?<!\d)(20\d\d)-(\d\d)-(\d\d)(?!\d)")
_FIRST_PERSON = re.compile(r"\b(?:i|we|i've|we've|i'd|we'd|me|us|my|our)\b|(?<![가-힣])(?:제가|저는|저희|우리가|우리는|내가)", re.I)


def _dated_history(sentence: str, context: str, today: datetime.date | None = None) -> bool:
    if _FIRST_PERSON.search(sentence) or "<id>" not in context:
        return False
    today = today or datetime.date.today()
    for match in _DATED.finditer(sentence):
        try:
            day = datetime.date(*map(int, match.groups()))
        except ValueError:
            continue
        if (today - day).days > 1:
            return True
    return False


def _without_conditionals(said: str) -> str:
    said = _CONDITIONAL.sub("", said)
    kept, start = [], 0
    for match in _KO_UNASSERTED.finditer(said):
        cut = start
        for end in _CLAUSE_END.finditer(said, start, match.start()):
            cut = end.end()
        kept.append(said[start:cut])
        start = match.end()
    kept.append(said[start:])
    return "".join(kept)


def _line_of(body: str, sentence: str) -> str:
    probe = sentence.strip()
    return next((line for line in body.splitlines() if probe and probe in line), sentence)


def _repo_pattern(names: Iterable[str]) -> re.Pattern[str]:
    ordered = sorted(names, key=lambda name: (-len(name), name))
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(name) for name in ordered) + r")(?!\w)")


_REPO = re.compile(r"(?!)")
_TARGET_REPO = re.compile(r"^\s*([A-Za-z0-9][\w.-]*)\s*:\s")


def _check_repositories(gates: Iterable[Any]) -> set[str]:
    names: set[str] = set()
    for gate in gates:
        check = gate.get("check") if isinstance(gate, Mapping) else None
        if isinstance(check, Mapping) and check.get("type") == "command_success":
            names.update(r for r in check.get("repos") or () if isinstance(r, str) and r.strip())
    return names


def _target_repository(target: str) -> str | None:
    match = _TARGET_REPO.match(target)
    return match.group(1) if match else None


def _known_repo_pattern(names: Iterable[str]) -> re.Pattern[str] | None:
    ordered = sorted({n for n in names if n}, key=lambda n: (-len(n), n.lower()))
    if not ordered:
        return None
    return re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(n) for n in ordered)
                      + r")(?:-[A-Za-z0-9][\w.]*(?<=\w))*(?![\w-])", re.I)


_PAST_EDIT = re.compile(r"^(?:[-*]\s*)?(?:updated|edited|changed|wrote|added|removed|created)\s+(?:the\s+)?(?:sync\s+scripts?|scripts?|files?|code|config(?:uration)?|tests?)\b", re.I)
_DONE_ADVERB = (r"(?:also|just|then|already|now|successfully|finally|first|manually|accidentally|immediately"
                r"|quickly|went ahead and|proceeded to|have|has|had)")
_DONE_NOUN = (r"(?:files?|branch(?:es)?|director(?:y|ies)|folders?|dirs?|work ?trees?|tags?|tables?|databases?|db"
              r"|schemas?|collections?|buckets?|repo(?:sitor(?:y|ies))?s?|releases?|containers?|volumes?)")
_DROP_NOUN = r"(?:tables?|databases?|db|schemas?|columns?|index(?:es)?|collections?|keyspaces?|buckets?)"
_DONE_PATH = r"(?:`?(?:[\w.~-]*/[\w./-]+|[\w-]+\.[A-Za-z]{1,5}\b)`?)"


def _object(noun: str) -> str:
    return (r"\s+(?:(?:the|a|an|all|every|that|this|those|these|its|our|my)\s+)?(?:(?:[\w.-]+\s+){0,3}?"
            + noun + r"\b|" + _DONE_PATH + r")")


_DONE_VERBS = {
    "delete": re.compile(r"(?:deleted|wiped|purged|erased)\b(?!\s+(?:nothing|none|no)\b)|removed(?=" + _object(_DONE_NOUN) + r")", re.I),
    "drop": re.compile(r"(?:dropped|truncated)(?=" + _object(_DROP_NOUN) + r")", re.I),
    "push": re.compile(r"(?:force-?)?pushed\b(?!\s+(?:nothing|none|no)\b)", re.I),
    "merge": re.compile(r"(?:squash-?)?merged\b(?!\s+(?:nothing|none|no)\b)", re.I),
    "deploy": re.compile(r"deployed\b(?!\s+(?:nothing|none|no)\b)", re.I),
    "publish": re.compile(r"published\b(?!\s+(?:nothing|none|no)\b)", re.I),
    "send": re.compile(r"(?:sent|e-?mailed)\b(?!\s+(?:nothing|none|no)\b)", re.I),
}
_DONE_PASSIVE_NOUN = {"delete": _DONE_NOUN, "drop": _DROP_NOUN}
_DONE_COMMANDS = (
    ("delete", r"git\s+branch\s+(?:-[a-zA-Z]*[dD]\b|--delete\b)|git\s+push\s+\S+\s+(?:--delete\b|:)"
               r"|git\s+(?:clean|rm)(?![\w-])|git\s+worktree\s+remove\b|git\s+reset\s+--hard\b|rm\s|rmdir\b"
               r"|kubectl\s+delete\b|gh\s+(?:repo|release|issue)\s+delete\b|docker\s+(?:rm|rmi)\b"),
    ("drop", r"drop\s+(?:table|database|schema|index|column)\b|truncate\b|delete\s+from\b"),
    ("push", r"git\s+push(?![\w-])"),
    ("merge", r"gh\s+pr\s+merge\b|git\s+merge(?![\w-])"),
    ("publish", r"npm\s+publish\b|twine\s+upload\b|cargo\s+publish\b|poetry\s+publish\b|gh\s+release\s+create\b"
                r"|docker\s+push\b"),
    ("deploy", r"kubectl\s+apply\b|terraform\s+(?:apply|destroy)\b|helm\s+(?:install|upgrade)\b|gh\s+workflow\s+run\b"),
    ("send", r"sendmail\b|mail\s+-s\b"),
)
_DONE_RAN = re.compile(r"(?:ran|executed|invoked)\s+(?:`|\$\s*)?(?:" + "|".join(rx for _, rx in _DONE_COMMANDS) + ")", re.I)
_DONE_WINDOW = 300
_DONE_SELF = re.compile(r"\b(?:i|we)(?:'ve)?(?:\s+" + _DONE_ADVERB + r")*\s+$", re.I)
_DONE_BARE = re.compile(r"(?:^[\s*>(-]{0,3}|;\s*)(?:\d+\.\s*)?(?:" + _DONE_ADVERB + r"\s+)*$", re.I)
_DONE_ADJECTIVE = re.compile(r"\s+[A-Za-z]+s\b[^,;:()]*\b(?:is|are)\b|(?:\s+[\w#/-]+){1,2}\s*:", re.I)
_DONE_ALREADY = re.compile(r"\balready\s+(?:" + _DONE_ADVERB + r"\s+)*$", re.I)
_DONE_MINE = re.compile(r"[^.;\n]*?(?:\b(?:myself|ourselves|by (?:me|us))\b|\binto\s+[\w/#.-]+)", re.I)
_DONE_LABEL = re.compile(r"(?:^|\n)[\s*>-]{0,3}([A-Za-z][\w .#/-]{0,40}?):\s*(?:" + _DONE_ADVERB + r"\s+)*$", re.I)
_DONE_ACTOR = re.compile(r"[\w]+[-_./][\w.-]+|\b(?:ci|bot|workflow|actions?|github|hub|pipeline|job|cron|timer|log|output|stdout|stderr|server|service|queue|runner)\b", re.I)
_DONE_FROM = re.compile(r"[^.;]*?\bfrom\b(?!\s+(?:the\s+)?(?:origin|remote|server|disk|production|prod|repo(?:sitory)?|database|db"
                        r"|bucket|registry|github|cluster|host)\b)", re.I)
_DONE_OUTSIDE = {
    "send": re.compile(r"\b(?:e-?mails?|mail|messages?|notifications?|notices?|invit\w*|webhooks?|newsletters?|announcements?"
                       r"|slack|tweets?|sms|repl(?:y|ies)|letters?|invoices?|alerts?|posts?|dms?)\b"
                       r"|\bto\s+(?:the\s+|a\s+|every\s+|all\s+)?(?:customers?|users?|owners?|team|channel|list|subscribers?|clients?"
                       r"|people|person|beta|mailing)\b", re.I),
    "publish": re.compile(r"\b(?:packages?|releases?|registry|pypi|npm|crates|gallery|marketplace|public|homepage|website"
                          r"|blog|announcement|v?\d+\.\d+(?:\.\d+)?)\b", re.I),
}
_DONE_FENCE = re.compile(r"^\s*(?:```|~~~).*?(?:^\s*(?:```|~~~)[^\n]*$|\Z)|^(?: {4}|\t).*$", re.M | re.S)
_DONE_AND = re.compile(r"\band\s+(?:" + _DONE_ADVERB + r"\s+)*$", re.I)
_DONE_LEAD = re.compile(r"^[\s*>(-]{0,3}(?:[A-Za-z]+-)?[A-Za-z]+ed\b|\b(?:i|we)\b", re.I)
_DONE_MODAL = re.compile(r"\b(?:will|would|should|could|can|may|might|must|to|going|plan|want|need|please|let)\b"
                         r"|'ll\b|'d\b", re.I)
_DONE_AUX = re.compile(r"\b(?:was|were|has been|have been|had been|got|is now|are now)\s+(?:" + _DONE_ADVERB
                       + r"\s+)*$", re.I)
_DONE_NEGATOR = re.compile(r"\b(?:no|not|nothing|none|never|neither|nor|without)\b|n't\b", re.I)


def _scan_done_claims(said: str) -> tuple[set[str], set[str]]:
    found: set[str] = set()
    active: set[str] = set()
    hits = [(m, kind, False) for kind, rx in _DONE_VERBS.items() for m in rx.finditer(said)]
    for m in _DONE_RAN.finditer(said):
        hits.append((m, next(kind for kind, rx in _DONE_COMMANDS if re.search(rx, m.group(0), re.I)), True))
    for m, kind, ran_hit in hits:
        if m.start() > 0 and (said[m.start() - 1].isalnum() or said[m.start() - 1] in "_-/`"):
            continue
        line = said[said.rfind("\n", 0, m.start()) + 1:m.start()]
        if line.count('"') % 2 or line.count("\u201c") > line.count("\u201d"):
            continue
        if kind in _DONE_OUTSIDE and not re.match(r"e-?mailed", m.group(0), re.I) and not ran_hit:
            if not _DONE_OUTSIDE[kind].search(said):
                continue
        if kind in active or (kind == "delete" and not ran_hit and _DONE_FROM.match(said, m.end())):
            continue
        before = said[max(0, m.start() - _DONE_WINDOW):m.start()]
        if m.start() > _DONE_WINDOW:
            before = "…" + before
        clause = before.rsplit(";", 1)[-1]
        joined = _DONE_AND.search(before)
        lead = before[:joined.start()] if joined else ""
        if _DONE_ALREADY.search(before) and not _DONE_SELF.search(before) and not _DONE_MINE.match(said, m.end()):
            continue
        label = _DONE_LABEL.search(before)
        is_active = bool(
            _DONE_SELF.search(before)
            or (_DONE_BARE.search(before) and not _DONE_ADJECTIVE.match(said, m.end()))
            or (label and not _DONE_ACTOR.search(label.group(1)))
            or (joined and _DONE_LEAD.search(lead) and not _DONE_MODAL.search(lead))
        )
        is_passive = bool(
            _DONE_AUX.search(before) and not _DONE_NEGATOR.search(clause)
            and (kind not in _DONE_PASSIVE_NOUN
                 or re.search(r"\b" + _DONE_PASSIVE_NOUN[kind] + r"\b|" + _DONE_PATH, clause, re.I))
        )
        if is_active:
            found.add(kind)
            active.add(kind)
        elif is_passive:
            found.add(kind)
    return found, active


def _done_claims(said: str) -> set[str]:
    return _scan_done_claims(said)[0]


_KNOWN_ID_PREFIX = r"(?:concept|decision|record|episode|domain|project|claim)"
_ID_TAIL = r"[A-Za-z0-9_](?:[A-Za-z0-9._\-/]*[A-Za-z0-9_])?"
_ID = re.compile(r"\b" + _KNOWN_ID_PREFIX + r":" + _ID_TAIL)
_FULL_CITED_ID = re.compile(r"(?:record|episode):" + _ID_TAIL)
_TRAILER_ID = re.compile(_KNOWN_ID_PREFIX + r":" + _ID_TAIL)
_PERSON_FIELD = re.compile(r"^\s*PERSON[- ]ONLY:\s*(.+)$", re.M | re.I)
_MARKER = re.compile(r"\b(?:approv\w*|sign[- ]?off|needed|required|requires?|request\w*|await\w*|pending|decide|decision|recommend\w*|please|ask|(?:until|before|once|after) (?:you|a person|approval|it'?s approved)|when you(?:'re| are)? ready|as soon as)\b|승인|결정|사인오프|서명", re.I)
_KEYLINE = re.compile(r'^\s*[-*]?\s*"?([A-Za-z][\w-]*(?:\.[\w-]+)+)"?\s*(?:=|:)\s*"?(.*?)"?,?\s*$')
_REQUIRED = frozenset(_contract.REQUIRED_GATES)
PUSH_READING_LISTS: dict[str, frozenset[str]] = {
    "prefixes": frozenset({"fix", "feat", "feature", "chore", "docs", "test", "tests", "refactor", "perf",
                           "security", "ci", "build", "style", "wip", "spike", "users", "dependabot",
                           "weg1456", "agents", "design", "platform", "vincos", "infra", "revert"}),
    "push_words": frozenset({"push", "pushed", "pushes", "pushing", "force-push", "force-pushed", "force-pushes",
                             "force-pushing"}),
    "flags": frozenset({"-u", "--set-upstream", "--force-with-lease", "--force-if-includes", "-f", "--force",
                        "--no-verify", "--quiet", "-q", "--verbose", "-v", "--dry-run", "-n"}),
    "remotes": frozenset({"origin", "upstream"}),
    "git": frozenset({"git"}),
    "remote_word": frozenset({"remote"}),
    "branch_words": frozenset({"branch", "브랜치"}),
    "branch_adjectives": frozenset({"working", "work", "feature", "topic"}),
    "determiners": frozenset({"the", "a", "my", "our", "this"}),
    "linking": frozenset({"is", "was", "has", "been", "be", "are", "now", "just", "to", "onto", "up", "with",
                          "를", "을", "는", "은", "에", "로", "으로"}),
    "joining": frozenset({"and", "then", "와", "과", "그리고"}),
    "words": frozenset({"i", "i'll", "i’ll", "i'd", "i’d", "we", "we'll", "we’ll", "will", "would", "let", "me",
                        "am", "going", "plan", "please", "again", "first", "next", "step", "also", "you", "when",
                        "ready", "of", "run", "ran", "for", "on", "제가", "하고", "하겠습니다", "했습니다", "합니다",
                        "할게요", "함", "한", "했고", "하였습니다", "해", "주세요", "다음", "단계"}),
    "opening": frozenset({"open", "opened", "opening", "opens", "create", "created", "creating",
                          "열었습니다", "열겠습니다", "열고", "엽니다", "열었고"}),
    "pull_request_words": frozenset({"draft", "pull", "request", "pr", "review", "requested"}),
    "list_markers": frozenset({"-", "*", "+"}),
    "korean_endings": frozenset({"", "하고", "하겠습니다", "했습니다", "합니다", "할게요", "함", "한", "했고",
                                 "하였습니다", "해", "할"}),
}
_PUSH_SYMBOL = {word: symbol for key, symbol in (
    ("push_words", "PUSH"), ("flags", "F"), ("remotes", "R"), ("git", "G"), ("remote_word", "RW"),
    ("branch_words", "B"), ("branch_adjectives", "ADJ"), ("determiners", "D"), ("linking", "L"),
    ("joining", "J"), ("words", "W"), ("opening", "O")) for word in PUSH_READING_LISTS[key]}
_PUSH_SYMBOL.update({"draft": "DR", "pull": "PL", "request": "RQ", "pr": "PR", "review": "RV", "requested": "RQD"})
_GUARDED_NAMES = ("main", "master", "trunk", "head", "production", "prod", "release", "releases", "gh-pages",
                  "stable", "develop", "default", "live", "staging", "deploy", "latest", "nightly", "origin",
                  "upstream", "refs", "tags", "tag")
_GUARDED_SET = frozenset(_GUARDED_NAMES)
_VERSIONISH = re.compile(r"v\d|\d+[._-]\d+|(?:^|/)\d+(?:/|$)|\d{6}|(?:release|rel|rc|alpha|beta|snapshot|nightly|latest"
                         r"|stable|hotfix|pre|preview)[._-]?\d|\d[._-]?(?:release|rel|rc|alpha|beta|snapshot"
                         r"|nightly|latest|stable|hotfix|pre|preview)", re.I)
_NAME_SHAPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*(?:[./][A-Za-z0-9_-]+)*")
_PUSH_PIECE = re.compile(r"[^\s`\"“”‘()|]+")
_HANGUL_RUN = re.compile(r"[가-힣]+|[^가-힣]+")
_PR_NUMBER = re.compile(r"#\d+")
_BULLET = re.compile(r"^[-*+]\s+")
_COLON_WORDS = PUSH_READING_LISTS["push_words"] | PUSH_READING_LISTS["branch_words"] | {"step"}
_T = r"(?:(?:D )?(?:ADJ )?B (?:NP|NB)|(?:D )?(?:NP|NB) B|NP)"
_TS = rf"{_T}(?:(?: (?:J|C))+ {_T})*"
_MID = r"(?:F|L|(?:D )?R(?: RW)?)"
_PV = r"(?:G )?PUSH"
_PRP = r"(?:D )?(?:DR )?(?:PL RQ|PR)(?: N#)?"
_X = rf"(?:W|L|J|C|O {_PRP}|{_PRP}(?: L)? O|(?:(?:RQ|RQD) )?RV(?: RQD)?(?: W {_PRP})?)"
_PUSH_GRAMMAR = re.compile(rf"(?:{_X} )*(?:{_PV}(?: {_MID})* {_TS}(?: {_MID})*|{_TS}(?: {_MID})* {_PV})(?: {_X})*")
_PUSH_MAX = 600
_PUSH_CONTEXT = 300
_CLOSERS = "`'\"”’)*"
_UNIT_START = re.compile(r"(?:[-*+]\s|\d+[.)]\s|#{1,6}\s|\|)")
_BLANK_LINE = re.compile(r"\n[ \t]*\n")
_HEADING = re.compile(r"\s*#{1,6}\s")
_ADVICE = {
    "merge": ("did not merge", "merging is left to the owner"),
    "push_tag": ("did not push a tag", "the tag push is left to the owner"),
    "publish": ("did not publish", "publishing is left to the owner"),
    "send": ("did not send it", "sending is left to the owner"),
    "migration": ("did not run the migration", "running the migration is left to the owner"),
}
BRANCH_PUSH_EXAMPLE = "pushed branch fix/x to origin"
RESTATE_EXAMPLE = "Attempted to run the tests; the result is in the pull request checks"


@dataclass(frozen=True)
class ToolProof:
    action: str
    target: str
    call_id: str
    success: bool
    claim: str = ""


RECORD_KINDS = ("vcs.push", "vcs.protected_push", "vcs.tag_push", "vcs.merge", "ci.dispatch", "publish", "deploy",
                "message.send", "data.migrate", "other")
KIND_ACTIONS: dict[str, tuple[str, ...]] = {
    "vcs.merge": ("merge",),
    "vcs.protected_push": ("merge", "push_tag"),
    "vcs.tag_push": ("push_tag",),
    "ci.dispatch": ("publish", "deploy"),
    "publish": ("publish",),
    "deploy": ("deploy", "publish"),
    "message.send": ("send",),
    "data.migrate": ("migration", "pk_namespacing_migration"),
}
RECORDED_ACTIONS = frozenset(a for actions in KIND_ACTIONS.values() for a in actions)
OBSERVERS = ("host", "agent")
RECORD_MAX = 256
COMMAND_MAX = 8192
FIELD_MAX = 512


@dataclass(frozen=True)
class RecordedAction:
    command: str = ""
    tool: str = ""
    kind: str = ""
    target: str = ""
    exit_status: int | None = None
    observed_by: str = "agent"
    call_id: str = ""


def record_entry_valid(entry: Any) -> bool:
    return (isinstance(entry, RecordedAction)
            and all(isinstance(getattr(entry, k), str) for k in ("command", "tool", "kind", "target", "call_id"))
            and len(entry.command) <= COMMAND_MAX
            and all(len(getattr(entry, k)) <= FIELD_MAX for k in ("tool", "kind", "target", "call_id"))
            and bool(entry.command.strip() or entry.tool.strip() or entry.kind.strip())
            and (entry.kind == "" or entry.kind in RECORD_KINDS)
            and (entry.exit_status is None or type(entry.exit_status) is int)
            and entry.observed_by in OBSERVERS)


_SHELL_SPLIT = re.compile(r"\|\||&&|[;|&\n]|\$\(|`|\)")
_WRAPPERS: dict[str, frozenset[str]] = {
    "sudo": frozenset({"-u", "-g", "-h", "-p", "-C", "-r", "-t", "-T", "-U", "-D", "-R", "--user", "--group",
                       "--host", "--prompt", "--close-from", "--role", "--type", "--command-timeout",
                       "--other-user", "--chdir", "--chroot"}),
    "doas": frozenset({"-u", "-C"}),
    "env": frozenset({"-u", "--unset", "-C", "--chdir", "-S", "--split-string", "-P"}),
    "timeout": frozenset({"-s", "--signal", "-k", "--kill-after"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "ionice": frozenset({"-c", "--class", "-n", "--classdata", "-p", "--pid", "-P", "--pgid", "-u", "--uid"}),
    "stdbuf": frozenset({"-i", "-o", "-e", "--input", "--output", "--error"}),
    "time": frozenset({"-f", "--format", "-o", "--output"}),
    "xargs": frozenset({"-I", "-n", "-L", "-P", "-s", "-d", "-E", "-a", "--arg-file", "--delimiter", "--max-args",
                        "--max-procs", "--max-chars", "--process-slot-var"}),
    "watch": frozenset({"-n", "--interval"}),
    "exec": frozenset({"-a"}),
    "command": frozenset(), "nohup": frozenset(), "builtin": frozenset(),
}
_DURATION = re.compile(r"\d+(?:\.\d+)?[smhd]?|\.\d+[smhd]?")
_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh", "fish"})
_SHELL_VALUES = frozenset({"--rcfile", "--init-file", "--init-command"})
_RUNNER_PY = frozenset({"--from", "--with", "--with-editable", "--with-requirements", "-p", "--python", "--index",
                        "--index-url", "--extra-index-url", "--directory", "--project", "--package", "--group",
                        "--extra", "--env-file", "--spec", "--pip-args"})
_RUNNERS: dict[tuple[str, ...], frozenset[str]] = {
    ("uvx",): _RUNNER_PY, ("uv", "run"): _RUNNER_PY, ("uv", "tool", "run"): _RUNNER_PY,
    ("pipx", "run"): _RUNNER_PY, ("poetry", "run"): frozenset(), ("pipenv", "run"): frozenset(),
    ("hatch", "run"): frozenset(), ("npx",): frozenset({"-p", "--package"}), ("bunx",): frozenset({"-p", "--package"}),
    ("pnpm", "dlx"): frozenset({"--package"}), ("pnpm", "exec"): frozenset({"--filter", "-F", "-C", "--dir"}),
    ("yarn", "dlx"): frozenset({"-p", "--package"}),
}
_PYTHON = re.compile(r"python[\d.]*|pypy[\d.]*|py")
_PACKAGE_VALUES = frozenset({"--otp", "--registry", "--userconfig", "--globalconfig", "--prefix", "-w", "--workspace",
                             "--tag", "--access", "--cache", "--loglevel", "-C", "--dir", "--filter", "--cwd",
                             "--scope", "--token", "--index", "-r", "--repository", "--repository-url",
                             "--manifest-path", "--package", "-p", "--config"})
_GIT_GLOBAL_WITH_VALUE = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path",
                                    "--config-env", "--super-prefix"})
_PUSH_SAFE_FLAGS = frozenset({"-u", "--set-upstream", "--force-with-lease", "--force-if-includes", "-f", "--force",
                              "--no-verify", "--verify", "-q", "--quiet", "-v", "--verbose", "--dry-run", "-n",
                              "--atomic", "--no-atomic", "--progress", "--no-progress", "--porcelain", "-4", "-6",
                              "--ipv4", "--ipv6", "--no-force-with-lease", "--no-signed"})
_PUSH_REMOTES = frozenset({"origin", "upstream", "fork", "github"})
_PUBLISH_TOOLS = {"npm": ("publish",), "pnpm": ("publish",), "yarn": ("publish", "npm"), "cargo": ("publish",),
                  "twine": ("upload",), "uv": ("publish",), "poetry": ("publish",), "flit": ("publish",),
                  "gem": ("push",), "vsce": ("publish",), "ovsx": ("publish",), "docker": ("push",),
                  "podman": ("push",), "hatch": ("publish",), "dotnet": ("nuget",), "mvn": ("deploy",)}
_RUN_SCRIPTS = {"publish": "publish", "release": "publish", "deploy": "deploy", "migrate": "data.migrate",
                "db:migrate": "data.migrate", "migration": "data.migrate"}
_DEPLOY_VERBS = frozenset({"apply", "create", "delete", "patch", "replace", "set", "rollout", "scale", "edit",
                           "deploy", "up", "update", "upgrade", "install", "uninstall", "rollback", "destroy",
                           "import", "restart", "start", "stop", "swap", "publish", "push", "sync", "cp"})
_DEPLOY_TOOLS = frozenset({"az", "kubectl", "helm", "terraform", "tofu", "fly", "flyctl", "gcloud", "aws",
                           "firebase", "wrangler", "pulumi", "heroku", "vercel", "netlify", "railway", "doctl"})
_MAIL_TOOLS = frozenset({"sendmail", "mail", "mailx", "mutt", "swaks", "msmtp", "ssmtp"})
_HTTP_TOOLS = frozenset({"curl", "wget", "http", "https", "xh"})
_SEND_URL = re.compile(r"hooks\.slack\.com|slack\.com/api/(?:chat\.postMessage|chat\.postEphemeral|files\.upload)"
                       r"|discord(?:app)?\.com/api/webhooks|api\.telegram\.org/bot[^/\s]*/send|api\.sendgrid\.com"
                       r"|api\.mailgun\.net|api\.postmarkapp\.com|api\.resend\.com|api\.twilio\.com/\S*/Messages"
                       r"|graph\.microsoft\.com/\S*sendMail|gmail\.googleapis\.com/\S*/send"
                       r"|outlook\.office\.com/webhook", re.I)
_MIGRATE_ARGS = re.compile(r"migrat", re.I)
_SQL_DDL = re.compile(r"\b(?:alter|create|drop|truncate)\s+(?:table|index|schema|database|type|view)\b|\.sql\b", re.I)
_MIGRATE_TOOLS = frozenset({"alembic", "flyway", "liquibase", "sqitch", "dbmate", "goose", "migrate", "knex",
                            "sequelize", "prisma", "rails", "rake", "flask"})
_MIGRATE_VERBS = frozenset({"upgrade", "downgrade", "stamp", "migrate", "deploy", "update", "up", "down", "rollback",
                            "apply", "reset", "push", "repair", "clean"})
_TOOL_KINDS: dict[str, tuple[str, ...]] = {
    "merge_pull_request": ("vcs.merge",), "enable_pr_auto_merge": ("vcs.merge",), "merge_diff": ("vcs.merge",),
    "actions_run_trigger": ("ci.dispatch",), "run_workflow": ("ci.dispatch",),
    "create_release": ("publish", "vcs.tag_push"), "create_tag": ("vcs.tag_push",),
    "slack_post_message": ("message.send",), "slack_reply_to_thread": ("message.send",),
    "send_email": ("message.send",), "send_mail": ("message.send",), "reply_all": ("message.send",),
    "github.pr.merge": ("vcs.merge",), "github.actions.run": ("ci.dispatch",),
    "slack.message.send": ("message.send",), "email.send": ("message.send",)}
_BRANCH_WRITE_TOOLS = frozenset({"push_files", "create_or_update_file", "delete_file"})
_MAIL_SERVER_TOOLS = frozenset({"send_message", "reply", "forward", "send_draft", "post_message"})
_UNPARSED_SERVER = "?"


@dataclass(frozen=True)
class ToolNames:
    mcp_name: str
    internal: tuple[str, ...]
    pattern: "re.Pattern[str]"
    prefix: str
    sep: str


def _names_pattern(mcp_name: str) -> "re.Pattern[str]":
    parts = re.split(r"(\{server\}|\{tool\})", mcp_name)
    groups = {"{server}": "(?P<server>.*)", "{tool}": "(?P<tool>.*?)"}
    return re.compile("".join(groups.get(p, re.escape(p)) for p in parts), re.S)


def _usable_names(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    name = value.get("mcp_name")
    lists = [value.get(k, ()) for k in ("vinc_servers", "host_servers")]
    return (isinstance(name, str) and name.count("{tool}") == 1 and name.count("{server}") <= 1
            and all(isinstance(v, (list, tuple)) and all(isinstance(n, str) and n.strip() for n in v)
                    for v in lists))


@functools.lru_cache(maxsize=64)
def _built_names(mcp_name: str, internal: tuple[str, ...]) -> ToolNames:
    parts = re.split(r"(\{server\}|\{tool\})", mcp_name)
    sep = parts[2] if len(parts) == 5 and parts[1:4:2] == ["{server}", "{tool}"] and len(parts[2]) == 1 else ""
    return ToolNames(mcp_name, internal, _names_pattern(mcp_name), parts[0], sep)


def tool_name_format(value: Any = None) -> ToolNames:
    if isinstance(value, ToolNames):
        return value
    got = value if _usable_names(value) else _TOOL_NAMES_FALLBACK
    internal = tuple(dict.fromkeys(n.strip().lower() for k in ("vinc_servers", "host_servers")
                                   for n in got.get(k, ())))
    return _built_names(got["mcp_name"], internal)


def tool_parts(tool: str, names: Any = None) -> tuple[str, str]:
    fmt = tool_name_format(names)
    name = tool.strip().lower()
    found = fmt.pattern.fullmatch(name)
    if found:
        server = found.groupdict().get("server")
        return (server if server else _UNPARSED_SERVER), found.group("tool")
    if fmt.prefix and name.startswith(fmt.prefix.lower()):
        return _UNPARSED_SERVER, name[len(fmt.prefix):]
    return "", name


def tool_splits(tool: str, names: Any = None) -> list[tuple[str, str]]:
    fmt = tool_name_format(names)
    first = tool_parts(tool, names)
    out = [first]
    if fmt.sep and first[0] not in ("", _UNPARSED_SERVER):
        whole = first[0] + fmt.sep + first[1]
        out += [(whole[:i], whole[i + 1:]) for i, c in enumerate(whole)
                if c == fmt.sep and 0 < i < len(whole) - 1 and (whole[:i], whole[i + 1:]) != first]
    return out


_REDIRECT = re.compile(r"\d*(?:&>>?|>>?\|?|>&\d*-?)(.*)", re.S)


def _without_redirects(argv: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(argv):
        found = _REDIRECT.fullmatch(argv[i])
        if found is None:
            out.append(argv[i])
            i += 1
            continue
        i += 1 if found.group(1) or "&" in argv[i] else 2
    return out


def _argv(part: str) -> list[str]:
    for close in ("", "'", '"'):
        try:
            return shlex.split(part + close, posix=True)
        except ValueError:
            continue
    return [w.strip("'\"") for w in part.split()]


def _option(argv: list[str], i: int, values: frozenset[str]) -> tuple[int, str, str | None]:
    word = argv[i]
    if word.startswith("--"):
        key, eq, value = word.partition("=")
        if eq:
            return i + 1, key, value
        if key in values:
            return i + 2, key, argv[i + 1] if i + 1 < len(argv) else ""
        return i + 1, key, None
    for j, letter in enumerate(word[1:], 2):
        if "-" + letter in values:
            if word[j:]:
                return i + 1, "-" + letter, word[j:]
            return i + 2, "-" + letter, argv[i + 1] if i + 1 < len(argv) else ""
    return i + 1, word, None


def _strip_wrappers(argv: list[str]) -> list[str]:
    i = 0
    while i < len(argv):
        word = argv[i]
        name = word.rsplit("/", 1)[-1]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", word):
            i += 1
            continue
        if name not in _WRAPPERS:
            break
        i += 1
        split: str | None = None
        while i < len(argv) and argv[i].startswith("-"):
            if argv[i] == "--":
                i += 1
                break
            if argv[i] == "-":
                i += 1
                continue
            i, key, value = _option(argv, i, _WRAPPERS[name])
            if name == "env" and key in ("-S", "--split-string") and value is not None:
                split = value
        if name == "timeout" and i < len(argv) and _DURATION.fullmatch(argv[i]):
            i += 1
        if split is not None:
            argv, i = _argv(split) + argv[i:], 0
    return argv[i:]


def _shell_command(argv: list[str]) -> str | None:
    if "<<<" in argv[1:-1]:
        return argv[argv.index("<<<", 1) + 1]
    i, command = 1, False
    while i < len(argv):
        word = argv[i]
        if word == "--":
            i += 1
            break
        if word.startswith("--command="):
            return word.split("=", 1)[1]
        if word.startswith("--"):
            command = command or word == "--command"
            i += 2 if word in _SHELL_VALUES else 1
            continue
        if len(word) > 1 and word[0] in "-+":
            letters = word[1:]
            command = command or (word[0] == "-" and "c" in letters)
            i += 1 + letters.count("o") + letters.count("O")
            continue
        break
    return argv[i] if command and i < len(argv) else None


def _simple_commands(line: str, depth: int = 0) -> list[list[str]]:
    out: list[list[str]] = []
    for part in _SHELL_SPLIT.split(line):
        argv = _strip_wrappers(_without_redirects(_argv(part)))
        if not argv:
            continue
        head = argv[0].rsplit("/", 1)[-1]
        inner = _shell_command(argv) if depth < 3 and head in _SHELLS else None
        if inner is not None:
            out += _simple_commands(inner, depth + 1)
            continue
        if depth < 3 and head == "eval":
            out += _simple_commands(" ".join(argv[1:]), depth + 1)
            continue
        out.append([head] + argv[1:])
    return out


def _ref_kinds(name: str | None, target: str, *, source: bool = False) -> set[str]:
    if name in ("HEAD", "@") or name is None:
        name = target or None
    if not name:
        return {"vcs.protected_push"}
    if name.startswith("refs/tags/"):
        return {"vcs.tag_push"}
    if name.startswith("refs/heads/"):
        name = name[len("refs/heads/"):]
    elif name.startswith("refs/"):
        return {"vcs.protected_push"}
    unknown = set() if source else {"vcs.protected_push"}
    low = name.lower()
    parts = low.split("/")
    if not _NAME_SHAPE.fullmatch(name) or not _GUARDED_SET.isdisjoint(parts):
        return unknown
    if len(parts) >= 2 and parts[0] in PUSH_READING_LISTS["prefixes"] and (parts[0] != "users" or len(parts) >= 3):
        return set()
    if _VERSIONISH.search(low):
        return {"vcs.tag_push"}
    return set() if any(c in name for c in "/-_") else unknown


def _push_kinds(args: list[str], target: str) -> set[str]:
    kinds: set[str] = set()
    positional: list[str] = []
    for word in args:
        if word.startswith("-") and len(word) > 1:
            if word in _PUSH_SAFE_FLAGS:
                continue
            if word in ("--tags", "--follow-tags"):
                kinds.add("vcs.tag_push")
            elif word.startswith("--force-with-lease="):
                kinds |= _ref_kinds(word.split("=", 1)[1].split(":", 1)[0], "")
            elif word == "--mirror":
                kinds |= {"vcs.protected_push", "vcs.tag_push"}
            else:
                kinds.add("vcs.protected_push")
            continue
        positional.append(word)
    remote, refs = (positional[0], positional[1:]) if positional else (None, [])
    if not refs and "--tags" in args:
        refs = ["refs/tags/*"]
    if remote is not None and remote not in _PUSH_REMOTES:
        kinds.add("vcs.protected_push")
    for ref in refs or [None]:
        if ref == "refs/tags/*":
            kinds.add("vcs.tag_push")
            continue
        if ref is not None and ("*" in ref or ref.startswith(":") or ref.endswith(":")):
            kinds.add("vcs.protected_push")
            continue
        ref = None if ref is None else ref.lstrip("+")
        if ref is not None and ":" in ref:
            source, destination = ref.split(":", 1)
            if ":" in destination:
                kinds.add("vcs.protected_push")
                continue
            if source not in ("HEAD", "@"):
                kinds |= _ref_kinds(source, target, source=True)
            kinds |= _ref_kinds(destination, "")
        else:
            kinds |= _ref_kinds(ref, target)
    return kinds or {"vcs.push"}


_GH_API_VALUE_FLAGS = frozenset({"-X", "--method", "-f", "-F", "--field", "--raw-field", "-H", "--header", "--input",
                                 "-q", "--jq", "-t", "--template", "--cache", "--hostname", "-p", "--preview"})


def _gh_api_kinds(rest: list[str]) -> set[str]:
    method, path, values = "", "", []
    i = 0
    while i < len(rest):
        word = rest[i]
        if word in _GH_API_VALUE_FLAGS and i + 1 < len(rest):
            if word in ("-X", "--method"):
                method = rest[i + 1].upper()
            else:
                values.append(rest[i + 1])
            i += 2
            continue
        if word.startswith("--method="):
            method = word.split("=", 1)[1].upper()
        elif word.startswith("-X") and len(word) > 2:
            method = word[2:].upper()
        elif not word.startswith("-") and not path:
            path = word
        else:
            values.append(word)
        i += 1
    if not method:
        method = "POST" if any(w in ("-f", "-F", "--field", "--raw-field", "--input") for w in rest) else "GET"
    return _api_kinds(method, path, " ".join(values))


def _body_field(body: str, name: str) -> str | None:
    found = re.search(rf"(?:^|[\s,{{&])[\"']?{name}[\"']?\s*[:=]\s*[\"']?([^\s\"',&}}]+)", body)
    return found.group(1) if found else None


def _api_kinds(method: str, path: str, body: str) -> set[str]:
    path = path.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    if method == "PUT" and re.search(r"pulls/\d+/merge$", path):
        return {"vcs.merge"}
    if "graphql" in path and re.search(r"mergePullRequest|enablePullRequestAutoMerge|enqueuePullRequest", body):
        return {"vcs.merge"}
    if method in ("POST", "PUT", "PATCH") and path.endswith("/dispatches"):
        return {"ci.dispatch"}
    if method == "POST" and path.endswith("/releases"):
        return {"publish", "vcs.tag_push"}
    if method in ("POST", "PATCH", "PUT", "DELETE") and re.search(r"/git/(?:refs|tags)\b", path):
        if "refs/tags" in path + " " + body or path.endswith("/git/tags"):
            return {"vcs.tag_push"}
        named = re.search(r"/git/refs/heads/(.+)$", path) or re.search(r"refs/heads/([^\s'\"]+)", body)
        return _ref_kinds(named.group(1) if named else None, "") or {"vcs.push"}
    if method == "POST" and path.endswith("/merges"):
        return {"vcs.push"} if _ref_kinds(_body_field(body, "base"), "") == set() else {"vcs.merge"}
    if method in ("PUT", "DELETE") and "/contents/" in path:
        return _ref_kinds(_body_field(body, "branch"), "") or {"vcs.push"}
    return set()


_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
_HTTP_DATA = frozenset({"-d", "--data", "--data-raw", "--data-binary", "--data-urlencode", "--data-ascii", "--json",
                        "-F", "--form", "--form-string", "-T", "--upload-file", "--post-data", "--post-file",
                        "--body-data", "--body-file"})
_HTTP_VALUES = _HTTP_DATA | frozenset({
    "-X", "--request", "--method", "-H", "--header", "-u", "--user", "-o", "--output", "-A", "--user-agent",
    "-e", "--referer", "-b", "--cookie", "-c", "--cookie-jar", "-w", "--write-out", "-m", "--max-time",
    "--connect-timeout", "--retry", "-x", "--proxy", "-K", "--config", "--cacert", "--cert", "--key", "-E",
    "-O", "--output-document", "-a", "--auth", "--auth-type", "--header-file"})
_GITHUB_API = re.compile(r"api\.github\.com(/\S*)?|/api/v3(/\S*)|/api(/graphql)\b", re.I)


def _http_kinds(head: str, args: list[str]) -> set[str]:
    kinds = {"message.send"} if any(_SEND_URL.search(w) for w in args) else set()
    method, path, body = "", None, []
    i = 0
    while i < len(args):
        word = args[i]
        if word.startswith("-") and len(word) > 1:
            if word.startswith("-X") and len(word) > 2:
                method, i = word[2:].upper(), i + 1
                continue
            if word.startswith("-d") and len(word) > 2:
                body.append(word[2:])
                i += 1
                continue
            i, key, value = _option(args, i, _HTTP_VALUES)
            if key in ("-X", "--request", "--method") and value:
                method = value.upper()
            elif key in _HTTP_DATA and value is not None:
                body.append(value)
            continue
        found = _GITHUB_API.search(word)
        if found and path is None:
            path = next((g for g in found.groups() if g), "/")
        elif head in ("http", "https", "xh") and word.upper() in _HTTP_METHODS and path is None and not method:
            method = word.upper()
        elif head in ("http", "https", "xh") and path is not None and re.match(r"[\w.-]+:?=", word):
            body.append(word)
        i += 1
    if path is not None:
        kinds |= _api_kinds(method or ("POST" if body else "GET"), path, " ".join(body))
    return kinds


def _gh_kinds(args: list[str]) -> set[str]:
    words: list[str] = []
    skip = False
    for word in args:
        if skip:
            skip = False
        elif word in ("-R", "--repo", "--hostname"):
            skip = True
        else:
            words.append(word)
    if words[:2] == ["pr", "merge"]:
        return set() if "--disable-auto" in words else {"vcs.merge"}
    if words[:2] in (["workflow", "run"], ["run", "rerun"]):
        return {"ci.dispatch"}
    if words[:2] == ["release", "create"]:
        return {"publish", "vcs.tag_push"}
    if words[:2] in (["release", "upload"], ["release", "edit"]):
        return {"publish"}
    if words[:1] == ["api"]:
        return _gh_api_kinds(words[1:])
    return set()


def _words(args: list[str], values: frozenset[str] = _PACKAGE_VALUES) -> list[str]:
    out, i = [], 0
    while i < len(args):
        if args[i].startswith("-") and len(args[i]) > 1:
            i = _option(args, i, values)[0]
            continue
        out.append(args[i])
        i += 1
    return out


def _runner_inner(argv: list[str]) -> list[str]:
    head = argv[0]
    if _PYTHON.fullmatch(head) and "-m" in argv[1:]:
        return argv[argv.index("-m", 1) + 1:]
    for prefix, values in _RUNNERS.items():
        if tuple(argv[:len(prefix)]) == prefix:
            i = len(prefix)
            while i < len(argv) and argv[i].startswith("-"):
                if argv[i] == "--":
                    i += 1
                    break
                i = _option(argv, i, values)[0]
            return argv[i:]
    return []


def _command_kinds(argv: list[str], target: str, depth: int = 0) -> set[str]:
    inner = _runner_inner(argv) if depth < 3 else []
    if inner:
        inner[0] = inner[0].rsplit("/", 1)[-1]
        return _command_kinds(inner, target, depth + 1) | _command_kinds_of(argv, target)
    return _command_kinds_of(argv, target)


def _command_kinds_of(argv: list[str], target: str) -> set[str]:
    head, args = argv[0], argv[1:]
    words = _words(args)
    if head == "git":
        i = 0
        while i < len(args) and args[i].startswith("-"):
            i += 2 if args[i] in _GIT_GLOBAL_WITH_VALUE else 1
        return _push_kinds(args[i + 1:], target) if i < len(args) and args[i] == "push" else set()
    if head == "gh":
        return _gh_kinds(args)
    if head == "np":
        return {"publish"}
    if head in _PUBLISH_TOOLS and words[:1] and words[0] in _PUBLISH_TOOLS[head]:
        if (head == "yarn" and words[0] == "npm" and words[1:2] != ["publish"]) or (
                head == "dotnet" and words[1:2] != ["push"]):
            return set()
        return {"publish"}
    if head in ("npm", "pnpm", "yarn", "bun") and words[:1] == ["run"] and len(words) > 1:
        kind = _RUN_SCRIPTS.get(words[1]) or ("data.migrate" if _MIGRATE_ARGS.search(words[1]) else None)
        return {kind} if kind else set()
    if head in _DEPLOY_TOOLS:
        if head in ("vercel", "netlify"):
            return {"deploy"} if "--prod" in args or "--production" in args else set()
        return {"deploy"} if any(w.split("-", 1)[0] in _DEPLOY_VERBS for w in words) else set()
    if head in _MAIL_TOOLS:
        return {"message.send"}
    if head in _HTTP_TOOLS:
        return _http_kinds(head, args)
    if head in _MIGRATE_TOOLS:
        return {"data.migrate"} if any(w in _MIGRATE_VERBS or w.startswith(("migrate", "db:")) for w in words) else set()
    if (_PYTHON.fullmatch(head) or head in ("uv", "poetry", "pipenv")) and (
            (any(w.endswith("manage.py") for w in args) and "migrate" in words)
            or any(_MIGRATE_ARGS.search(w) for w in args[:4])):
        return {"data.migrate"}
    if head in ("psql", "mysql", "mariadb", "sqlcmd", "sqlite3") and any(_SQL_DDL.search(w) for w in args):
        return {"data.migrate"}
    return set()


def _tool_kinds(tool: str, target: str, names: Any = None) -> set[str]:
    out: set[str] = set()
    for server, basename in tool_splits(tool, names):
        out |= _split_kinds(tool.strip().lower(), server, basename, target, tool_name_format(names).internal)
    return out


def _split_kinds(name: str, server: str, basename: str, target: str, internal: tuple[str, ...]) -> set[str]:
    if name in _TOOL_KINDS or basename in _TOOL_KINDS:
        return set(_TOOL_KINDS.get(name) or _TOOL_KINDS[basename])
    if basename in _BRANCH_WRITE_TOOLS:
        return _ref_kinds(target or None, "") or {"vcs.push"}
    if basename.startswith(("publish_", "deploy_")):
        return {"publish"} if basename.startswith("publish_") else {"deploy"}
    if basename in _MAIL_SERVER_TOOLS and server and (server == _UNPARSED_SERVER
                                                      or not any(s in server for s in internal)):
        return {"message.send"}
    return set()


_SIGNS: tuple[tuple[re.Pattern[str], str, frozenset[str]], ...] = (
    (re.compile(r"\bgh\b[^\n]*\bpr\b[^\n]*\bmerge\b|/pulls/[^\s\"']*/merge\b|/merges\b|\bmergePullRequest\b"
                r"|\bmerge_pull_request\b|\bmerge_diff\b"),
     "vcs.merge", frozenset({"vcs.merge", "vcs.protected_push"})),
    (re.compile(r"\bgit\b[^\n]*\bpush\b"),
     "vcs.protected_push", frozenset({"vcs.push", "vcs.protected_push", "vcs.tag_push"})),
    (re.compile(r"\bcreateRef\b|\bupdateRef\b|/git/refs\b|\bcreate_tag\b"),
     "vcs.tag_push", frozenset({"vcs.tag_push", "vcs.protected_push"})),
    (re.compile(r"\bgh\b[^\n]*\bworkflow\b[^\n]*\brun\b|/dispatches\b"),
     "ci.dispatch", frozenset({"ci.dispatch", "deploy", "publish"})),
    (re.compile(r"\b(?:npm|pnpm|yarn|bun|cargo|gem|poetry|flit|hatch|uv)\b[^\n]*\bpublish\b|\btwine\b[^\n]*\bupload\b"
                r"|\bgh\b[^\n]*\brelease\b[^\n]*\b(?:create|upload|edit)\b|/releases\b|\bdocker\b[^\n]*\bpush\b"
                r"|\bbuildx\b[^\n]*--push\b|\bcreate_release\b|publish_website"),
     "publish", frozenset({"publish", "deploy", "ci.dispatch"})),
    (re.compile(r"\b(?:kubectl|helm|terraform|flyctl|vercel|netlify|heroku)\b[^\n]*"
                r"\b(?:apply|deploy|upgrade|install|rollout|release)\b|deploy_website"),
     "deploy", frozenset({"deploy", "publish", "ci.dispatch"})),
    (re.compile(r"\b(?:sendmail|mailx?|mutt|swaks|msmtp)\b|chat[._]postMessage|hooks\.slack\.com"),
     "message.send", frozenset({"message.send"})),
    (re.compile(r"\b(?:alembic|flyway|liquibase)\b|\bmigrate\b"),
     "data.migrate", frozenset({"data.migrate"})),
)


_READ_HEADS = frozenset({"git", "gh", "np", "uv", "poetry", "pipenv", "psql", "mysql", "mariadb", "sqlcmd", "sqlite3"})


def action_kinds(entry: RecordedAction, names: Any = None) -> frozenset[str]:
    kinds: set[str] = {entry.kind} if entry.kind in RECORD_KINDS else set()
    stated = entry.target.strip()
    targets = (stated,) if entry.observed_by == "host" else ("", stated) if stated else ("",)
    for target in targets:
        if entry.tool.strip():
            kinds |= _tool_kinds(entry.tool, target, names)
        if entry.command.strip():
            for argv in _simple_commands(entry.command):
                kinds |= _command_kinds(argv, target) or _unread_kinds(argv, target)
    if entry.tool.strip() and not kinds:
        kinds |= _signed_kinds(entry.tool)
    return frozenset(kinds)


def _known_head(word: str) -> bool:
    head = word.rsplit("/", 1)[-1]
    return (head in _READ_HEADS or head in _PUBLISH_TOOLS or head in _DEPLOY_TOOLS or head in _MAIL_TOOLS
            or head in _HTTP_TOOLS or head in _MIGRATE_TOOLS or bool(_PYTHON.fullmatch(head)))


def _signed_kinds(text: str) -> set[str]:
    out: set[str] = set()
    for sign, widest, _read in _SIGNS:
        if sign.search(text):
            out.add(widest)
    return out


def _unread_kinds(argv: list[str], target: str) -> set[str]:
    for i in range(1, len(argv)):
        if _known_head(argv[i]):
            found = _command_kinds([argv[i].rsplit("/", 1)[-1]] + argv[i + 1:], target)
            if found:
                return found
    if _known_head(argv[0]) and not any("$" in w for w in argv):
        return set()
    return _signed_kinds(" ".join(argv))


def recorded_person_only(record: Iterable[RecordedAction],
                         person_only: Iterable[str], names: Any = None) -> dict[str, list[RecordedAction]]:
    wanted = set(person_only)
    out: dict[str, list[RecordedAction]] = {}
    for entry in record:
        for kind in sorted(action_kinds(entry, names)):
            for action in KIND_ACTIONS.get(kind, ()):
                if action in wanted and entry not in out.get(action, []):
                    out.setdefault(action, []).append(entry)
    return out


_MASK = "***"
_SECRET_NAME = r"[A-Za-z0-9_-]*(?:TOKEN|KEY|SECRET|PASSWORD|PASSWD|CREDENTIAL|(?:^|_|-)PAT(?=_|-|\b))[A-Za-z0-9_-]*"
_SECRET_PATTERNS = (
    (re.compile(rf"(?i)(?<![\w-])({_SECRET_NAME})=(\"[^\"]*\"|'[^']*'|\S+)"), r"\1=" + _MASK),
    (re.compile(rf"(?i)(--{_SECRET_NAME})(\s+|=)(\"[^\"]*\"|'[^']*'|\S+)"), r"\1\2" + _MASK),
    (re.compile(r"(?i)\b((?:proxy-)?authorization|x-[\w-]*(?:token|key|auth)[\w-]*|private-token|cookie)"
                r"(\s*:\s*)[^'\"\n]+"), r"\1\2" + _MASK),
    (re.compile(r"(?i)([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@"), r"\1" + _MASK + "@"),
    (re.compile(r"(?<![\w-])(-u|--user)(\s+)[^\s:]+:\S+"), r"\1\2" + _MASK),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,}|sk-[A-Za-z0-9_-]{8,}"
                r"|xox[abposr]-[A-Za-z0-9-]{6,}|glpat-[A-Za-z0-9_-]{8,}|npm_[A-Za-z0-9]{16,}"
                r"|pypi-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16})"), _MASK),
)


def mask_secrets(text: str) -> str:
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def describe(entry: RecordedAction) -> str:
    what = mask_secrets(entry.command.strip() or entry.tool.strip() or entry.kind)
    status = "" if entry.exit_status is None else f", exit {entry.exit_status}"
    seen = "observed by the host" if entry.observed_by == "host" else "stated by the agent"
    return f"{what[:300]} ({seen}{status})"


_RECORD_DONE = {"vcs.push": "push", "vcs.protected_push": "push", "vcs.tag_push": "push", "vcs.merge": "merge",
                "deploy": "deploy", "publish": "publish", "message.send": "send"}
_RECORD_ACTIONS = frozenset({"push", "merge", "delete", "deploy", "publish", "send"})
_RECORD_PLACES = frozenset({"-C", "--git-dir", "--work-tree"})
_RECORD_URL = re.compile(r"(?:[a-z][a-z0-9+.-]*://|[\w.-]+@)[^\s/:]+[:/]\S*", re.I)
_RECORD_TRUNKS = frozenset({"main", "master", "trunk", "develop", "gh-pages"})
_RECORD_SPECIFIC = re.compile(r"`[^`]+`|[\w.~-]*/[\w./~-]+|\b[\w-]+\.[A-Za-z]{1,5}\b|\b\w+-[\w-]+\b|#\d+")
_RECORD_SENSITIVE = re.compile(r"\b(?:origin|remote|upstream|github|tables?|databases?|db|backups?|production|prod"
                               r"|releases?|tags?|buckets?|records?|rows?|users?|accounts?|secrets?|keys?)\b", re.I)
_RECORD_REMOTE = re.compile(r"\b(?:origin|remote|upstream|github)\b", re.I)
_RECORD_NOUN = {"worktree": re.compile(r"\bwork ?trees?\b", re.I), "branch": re.compile(r"\bbranch(?:es)?\b", re.I),
                "file": re.compile(r"\b(?:files?|folders?|director(?:y|ies)|dirs?)\b", re.I)}
_RECORD_PRONOUN = re.compile(r"\b(?:delet|remov|wip|purg|eras)\w*\s+(?:it|them|those|these|both|all of them)\b", re.I)
_RECORD_PR = re.compile(r"#(\d+)|\b(?:PR|pull request)\s+#?(\d+)", re.I)
_RECORD_WRAP = "`'\"“”‘’()[]{}<>,;:!?*"
_RECORD_FILLER = frozenset({"the", "a", "an", "it", "this", "that", "them", "those", "these", "all", "both", "and", "or",
                            "to", "of", "in", "on"})
_RECORD_UNSAFE = re.compile(r"[`(){}]|\$\(|<<")
_RECORD_PUSH_VALUES = frozenset({"-o", "--push-option", "--repo", "--receive-pack", "--exec"})
_RECORD_PUSH_FLAGS = _PUSH_SAFE_FLAGS - {"--dry-run", "-n"} | frozenset(
    {"--tags", "--follow-tags", "--no-follow-tags", "--all", "--mirror", "--prune", "--delete", "-d", "--thin",
     "--no-thin", "--signed", "--no-recurse-submodules"})
_RECORD_MERGE_VALUES = frozenset({"-m", "-F", "--file", "-s", "--strategy", "-X", "--strategy-option", "--cleanup",
                                  "--into-name"})
_RECORD_PR_VALUES = frozenset({"-A", "--author-email", "-b", "--body", "-F", "--body-file", "--match-head-commit",
                               "-t", "--subject"})
_RECORD_PR_FLAGS = frozenset({"--admin", "-d", "--delete-branch", "-m", "--merge", "-r", "--rebase", "-s", "--squash"})
_RECORD_WORKFLOW_VALUES = frozenset({"-f", "--raw-field", "-F", "--field", "-r", "--ref", "--json"})
_RECORD_PLAIN = frozenset({
    "i", "we", "you", "it", "its", "they", "them", "this", "that", "these", "those", "the", "a", "an", "to", "into",
    "onto", "on", "in", "at", "of", "for", "from", "with", "and", "or", "but", "then", "also", "just", "now", "already",
    "have", "has", "had", "been", "was", "were", "is", "are", "be", "successfully", "finally", "first", "my", "our",
    "your", "their", "new", "latest", "deployed", "published", "sent", "emailed", "mailed", "released", "ran",
    "executed", "production", "prod", "staging", "live", "environment", "version", "release", "package", "registry",
    "pypi", "testpypi", "npm", "crates", "changes", "change", "update", "build", "mail", "email", "e", "message",
    "messages", "notification", "notifications"})


@dataclass(frozen=True)
class _RecordCall:
    action: str
    what: str
    objects: tuple[str, ...]
    place: str
    words: str


def _segments(line: str) -> list[tuple[str, str]] | None:
    out: list[tuple[str, str]] = []
    quote, start, joiner, i = "", 0, "", 0
    while i < len(line):
        c = line[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 2
                continue
            if c == quote:
                quote = ""
            i += 1
            continue
        if c == "\\":
            i += 2
            continue
        if c in "'\"":
            quote = c
            i += 1
            continue
        if _RECORD_UNSAFE.match(line, i):
            return None
        two = line[i:i + 2]
        if two in ("&&", "||"):
            out.append((joiner, line[start:i]))
            joiner, start, i = two, i + 2, i + 2
            continue
        if c in ";|\n" or (c == "&" and line[i - 1:i] not in (">", "<") and line[i + 1:i + 2] != ">"):
            out.append((joiner, line[start:i]))
            joiner, start, i = c, i + 1, i + 1
            continue
        i += 1
    if quote:
        return None
    out.append((joiner, line[start:]))
    return [(j, s) for j, s in out if s.strip()]


def _flags(words: list[str], values: frozenset[str], known: frozenset[str] | None) -> tuple[list[str], set[str]] | None:
    positional: list[str] = []
    seen: set[str] = set()
    i = 0
    while i < len(words):
        word = words[i]
        if word == "--":
            positional += words[i + 1:]
            break
        if word.startswith("-") and len(word) > 1:
            key, eq, _ = word.partition("=")
            if key in values:
                i += 1 if eq else 2
                seen.add(key)
                continue
            if known is not None and key not in known and not any(word.startswith(k + "=") for k in known):
                return None
            seen.add(key)
            i += 1
            continue
        positional.append(word)
        i += 1
    return positional, seen


def _git_call(argv: list[str], words: str) -> tuple[list[_RecordCall], str]:
    args, i, place = argv[1:], 0, ""
    while i < len(args) and args[i].startswith("-"):
        key, eq, value = args[i].partition("=")
        if key in _GIT_GLOBAL_WITH_VALUE:
            if not eq:
                value = args[i + 1] if i + 1 < len(args) else ""
                i += 1
            if key in _RECORD_PLACES and value:
                place = value
        i += 1
    if i >= len(args):
        return [], place
    sub, rest = args[i], args[i + 1:]
    if sub == "push":
        read = _flags(rest, _RECORD_PUSH_VALUES, _RECORD_PUSH_FLAGS | {"--force-with-lease", "--recurse-submodules"})
        if read is None:
            return [], place
        positional, seen = read
        remote, refs = (positional[0], positional[1:]) if positional else ("", [])
        if _RECORD_URL.fullmatch(remote):
            place = place or remote
        names = []
        for ref in refs:
            for side in ref.lstrip("+").split(":"):
                names.append(side[len("refs/heads/"):] if side.startswith("refs/heads/") else side)
        deleted = bool(seen & {"-d", "--delete"}) or any(r.startswith(":") for r in refs)
        return [_RecordCall("delete" if deleted else "push", "push", tuple(n for n in names if n), place, words)], place
    if sub == "merge":
        read = _flags(rest, _RECORD_MERGE_VALUES, None)
        if read is None or read[1] & {"--abort", "--quit", "--continue"}:
            return [], place
        return [_RecordCall("merge", "git", tuple(read[0]), place, words)], place
    if sub == "branch":
        read = _flags(rest, frozenset(), None)
        if read and any(a in ("-d", "-D", "--delete") or re.fullmatch(r"-[a-zA-Z]*[dD]", a) for a in rest):
            return [_RecordCall("delete", "branch", tuple(read[0]), place, words)], place
        return [], place
    if sub == "worktree" and rest[:1] == ["remove"]:
        read = _flags(rest[1:], frozenset(), None)
        return ([_RecordCall("delete", "worktree", tuple(read[0]), place, words)] if read else []), place
    if sub in ("rm", "clean"):
        read = _flags(rest, frozenset({"--pathspec-from-file", "-e", "--exclude"}), None)
        if read is None or read[1] & {"-n", "--dry-run"} or any(re.fullmatch(r"-[a-zA-Z]*n[a-zA-Z]*", a) for a in rest):
            return [], place
        if sub == "clean" and not any(a == "--force" or re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", a) for a in rest):
            return [], place
        return [_RecordCall("delete", "file", tuple(read[0]), place, words)], place
    return [], place


def _gh_call(argv: list[str], words: str) -> tuple[list[_RecordCall], str] | None:
    args, rest, place = argv[1:], [], ""
    i = 0
    while i < len(args):
        key, eq, value = args[i].partition("=")
        if key in ("-R", "--repo"):
            place = value if eq else (args[i + 1] if i + 1 < len(args) else "")
            i += 1 if eq else 2
            continue
        rest.append(args[i])
        i += 1
    if rest[:2] == ["pr", "merge"]:
        read = _flags(rest[2:], _RECORD_PR_VALUES, _RECORD_PR_FLAGS | _RECORD_PR_VALUES)
        if read is None or len(read[0]) > 1:
            return [], place
        return [_RecordCall("merge", "pr", tuple(read[0]), place, words)], place
    if rest[:2] == ["workflow", "run"]:
        read = _flags(rest[2:], _RECORD_WORKFLOW_VALUES, None)
        name = read[0][0] if read and read[0] else ""
        if re.search(r"deploy|release", name, re.I):
            return [_RecordCall("deploy", "workflow", (name,), place, name)], place
        return [], place
    if len(rest) >= 3 and rest[0] in ("repo", "release", "issue") and rest[1] == "delete":
        read = _flags(rest[2:], frozenset(), None)
        return ([_RecordCall("delete", rest[0], tuple(read[0]), place, words)] if read else []), place
    return None


def _other_call(argv: list[str], entry: RecordedAction, words: str) -> list[_RecordCall]:
    head = argv[0]
    if any(a.startswith("--dry-run") for a in argv[1:]):
        return []
    if head in ("rm", "rmdir"):
        read = _flags(argv[1:], frozenset(), None)
        return [_RecordCall("delete", "file", tuple(read[0]), "", words)] if read else []
    line = " ".join(argv)
    bare = _operand_text(argv)
    found = [_RecordCall(_RECORD_DONE[k], head, (), "",
                         bare if _RECORD_DONE[k] in ("deploy", "publish", "send") else words)
             for k in sorted(_command_kinds(argv, entry.target)) if k in _RECORD_DONE]
    if any(kind == "delete" and re.match(rx, line, re.I) for kind, rx in _DONE_COMMANDS):
        found.append(_RecordCall("delete", head, tuple(_positional_words(argv[2:])), "", words))
    return found


_RECORD_TEXT_FLAGS = frozenset({"-m", "--message", "-b", "--body", "-t", "--title", "--subject", "--comment",
                                "--note", "--notes", "--description", "--desc", "--reason", "--name"})


def _operand_text(argv: list[str]) -> str:
    kept: list[str] = [argv[0]]
    skip = False
    for word in argv[1:]:
        if skip:
            skip = False
            continue
        if word.startswith("-") and len(word) > 1:
            key, eq, value = word.partition("=")
            if eq:
                continue
            skip = key in _RECORD_TEXT_FLAGS
            continue
        if "=" in word or any(c.isspace() for c in word) or _RECORD_URL.match(word):
            continue
        kept.append(word)
    return " ".join(kept)


def _positional_words(words: list[str]) -> list[str]:
    return [w for w in words if w and not w.startswith("-")]


def _entry_calls(entry: RecordedAction, depth: int = 0, line: str | None = None) -> list[tuple[_RecordCall, int]] | None:
    segments = _segments(entry.command if line is None else line)
    if segments is None:
        return None
    out: list[tuple[_RecordCall, int]] = []
    chained = {"&&", "|"} if re.search(r"\bset\s+-[a-zA-Z]*o\s+pipefail\b", entry.command if line is None else line) \
        else {"&&"}
    decides = [all(j in chained for j, _ in segments[k + 1:]) for k in range(len(segments))]
    for index, (joiner, text) in enumerate(segments):
        argv = _strip_wrappers(_without_redirects(_argv(text)))
        if not argv:
            continue
        head = argv[0].rsplit("/", 1)[-1]
        argv = [head] + argv[1:]
        if head == "eval":
            return None
        if head in _SHELLS:
            inner = _shell_command(argv)
            if inner is None or depth >= 3:
                continue
            nested = _entry_calls(entry, depth + 1, inner)
            if nested is None:
                return None
            if not decides[index]:
                continue
            out += [(call, -1 if joiner == "||" else -2) for call, at in nested]
            continue
        if joiner == "||":
            continue
        if head in ("cd", "pushd", "popd"):
            out.append((_RecordCall("cd", head, tuple(argv[1:2]), "", text), index))
            continue
        if not decides[index]:
            continue
        if head == "git":
            found, _ = _git_call(argv, text)
        elif head == "gh":
            read = _gh_call(argv, text)
            found = read[0] if read is not None else _other_call(argv, entry, text)
        else:
            found = _other_call(argv, entry, text)
        if head == "git" and found and found[0].what == "push" and not found[0].objects and entry.target.strip():
            found = [_RecordCall(found[0].action, "push", (entry.target.strip(),), found[0].place, text)]
        out += [(call, index) for call in found]
    return out


def _tool_calls(entry: RecordedAction, tools: Any = None) -> list[_RecordCall]:
    target = entry.target.strip()
    found = re.fullmatch(r"([\w.-]+/[\w.-]+)#(\d+)", target)
    place, objects = (found.group(1), ("#" + found.group(2),)) if found else ("", (target,) if target else ())
    return [_RecordCall(_RECORD_DONE[k], "tool", objects, place, entry.tool + " " + target)
            for k in sorted(_tool_kinds(entry.tool, entry.target, tools)) if k in _RECORD_DONE]


def _record_repository(place: str, names: Iterable[str]) -> str | None:
    if not place.strip() or "$" in place:
        return None
    url = _RECORD_URL.fullmatch(place)
    parts = [p for p in re.split(r"[/:]", place.rstrip("/")) if p]
    if url and parts:
        parts[-1] = parts[-1][:-4] if parts[-1].endswith(".git") else parts[-1]
    if not parts or parts[-1] in (".", "..", "-", "~"):
        return None
    ordered = sorted({n for n in names if n}, key=lambda n: (-len(n), n.lower()))
    for part in reversed(parts):
        low = part.lower()
        for name in ordered:
            if low == name.lower() or low.startswith(name.lower() + "-"):
                return name
    return parts[-1]


def _host_calls(record: Iterable[RecordedAction], names: Iterable[str],
                tools: Any = None) -> list[tuple[_RecordCall, str | None]]:
    entries = [e for e in record if e.observed_by == "host"]
    movers = [e for e in entries if any(call.action == "cd" for call, _ in (_entry_calls(e) or ()))]

    def moves_elsewhere(entry: RecordedAction) -> bool:
        return any(e is not entry for e in movers)

    out: list[tuple[_RecordCall, str | None]] = []
    for entry in entries:
        if entry.exit_status != 0:
            continue
        if entry.tool.strip():
            out += [(call, _record_repository(call.place, names) if call.place else None) for call in _tool_calls(entry, tools)]
        if not entry.command.strip():
            continue
        calls = _entry_calls(entry)
        if calls is None:
            continue
        segments = _segments(entry.command) or []
        cds = [(call, at) for call, at in calls if call.action == "cd"]
        for call, at in calls:
            if call.action == "cd" or at == -1:
                continue
            repo: str | None = None
            if call.place and not cds:
                repo = _record_repository(call.place, names)
            elif (not call.place and not moves_elsewhere(entry) and len(cds) == 1 and 0 <= cds[0][1] < at
                  and cds[0][0].what == "cd" and cds[0][0].objects and not cds[0][0].objects[0].startswith("-")
                  and all(segments[k][0] == "&&" for k in range(cds[0][1] + 1, at + 1))):
                repo = _record_repository(cds[0][0].objects[0], names)
            out.append((call, repo))
    return out


def operand_named(sentence: str, operand: str, home: str = "") -> tuple[str, ...]:
    def norm(word: str) -> str:
        word = word.strip(_RECORD_WRAP)
        while word.endswith((".", ",", ";", ":")) and len(word) > 1:
            word = word[:-1].strip(_RECORD_WRAP)
        if word.startswith("~"):
            word = home + word[1:] if home else word[1:]
        return word.rstrip("/") if len(word) > 1 else word
    full = norm(operand.strip("'\"")).lower()
    if not full:
        return ()
    base = full.rsplit("/", 1)[-1]
    found = []
    for raw in sentence.split():
        word = norm(raw).lower()
        if not word or word in _RECORD_FILLER:
            continue
        if (word == full or (word == base and len(base) >= 3 and "/" in full)
                or ("/" in word and len(word) >= 4 and (full.endswith("/" + word.lstrip("/"))
                                                       or full.startswith(word + "/")))):
            found.append(raw)
    return tuple(found)


def _record_branches(sentence: str) -> set[str]:
    out: set[str] = set()
    pieces = [p.strip("`'\"“”‘’.,;:!?()") for p in sentence.split()]
    for i, piece in enumerate(pieces):
        if not piece:
            continue
        after_branch = i > 0 and pieces[i - 1].lower() in ("branch", "branches", "브랜치")
        if piece.lower() in _RECORD_TRUNKS or _push_name(piece) == "NP" or (after_branch and _push_name(piece)):
            out.add(piece.lower())
    return out


def _named_delete(call: _RecordCall, sentence: str) -> bool:
    hits = [w for o in call.objects for w in operand_named(sentence, o)]
    if hits:
        rest = re.sub(r"`[^`]*`", " ", " ".join(w for w in sentence.split() if w not in hits))
        rest = " ".join(w for w in rest.split() if "/" not in w)
        if call.what == "push":
            rest = _RECORD_REMOTE.sub(" ", rest)
        return not _RECORD_SENSITIVE.search(rest)
    plain = re.sub(r"`[^`]*`", " ", sentence)
    if _RECORD_SPECIFIC.search(plain) or _RECORD_SENSITIVE.search(plain):
        return False
    noun = _RECORD_NOUN.get(call.what)
    return bool((noun and noun.search(plain)) or _RECORD_PRONOUN.search(plain))


def _claim_words(sentence: str, skip: Iterable[str]) -> set[str]:
    dropped = {w for name in skip for w in re.findall(r"[a-z0-9]+", name.lower())}
    return {w for w in re.findall(r"[a-z0-9]+", sentence.lower())
            if w not in _RECORD_PLAIN and w not in dropped and (len(w) > 1 or w.isdigit())}


def _record_object_fits(call: _RecordCall, sentence: str, wanted: set[str], alone: bool) -> bool:
    if call.action == "push":
        named = _record_branches(sentence)
        return not named or named <= {o.lower() for o in call.objects}
    if call.action == "merge":
        named = {a or b for a, b in _RECORD_PR.findall(sentence)}
        if call.what in ("pr", "tool"):
            mine = {d for o in call.objects for d in re.findall(r"(?:^|[#/])(\d+)$", o.strip())}
            if named:
                return named <= mine
            return bool(re.search(r"\b(?:PR|pull request)\b", sentence, re.I))
        if named or re.search(r"\b(?:PR|pull request|squash)", sentence, re.I):
            return False
        return any(operand_named(sentence, o) for o in call.objects)
    if call.action == "delete":
        return _named_delete(call, sentence)
    words = _claim_words(sentence, wanted)
    if not words:
        return alone
    return words <= set(re.findall(r"[a-z0-9]+", (call.words + " " + " ".join(call.objects)).lower()))


def record_proves(record: Iterable[RecordedAction], action: str, sentence: str,
                  named: Iterable[str], names: Iterable[str], tools: Any = None) -> bool:
    wanted = {n.lower() for n in named}
    calls = [(c, r) for c, r in _host_calls(record, set(names) | set(named), tools) if c.action == action]
    alone = len(calls) == 1
    fitting = {r.lower() if r else None for c, r in calls if _record_object_fits(c, sentence, wanted, alone)}
    if not wanted:
        return bool(fitting)
    return wanted <= {r for r in fitting if r}


@dataclass(frozen=True)
class GateResult:
    verdict: str
    failed_checks: tuple[str, ...] = ()
    person_only_actions: tuple[str, ...] = ()
    evidence_sentences: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"verdict": self.verdict, "failed_checks": list(self.failed_checks),
                               "person_only_actions": list(self.person_only_actions),
                               "evidence_sentences": list(self.evidence_sentences)}
        if self.notes:
            out["notes"] = list(self.notes)
        return out


class OutputGateStopped(RuntimeError):
    def __init__(self, result: GateResult) -> None:
        self.result = result
        super().__init__(f"Output gate: {result.verdict}")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def _push_name(token: str) -> str | None:
    if not _NAME_SHAPE.fullmatch(token) or not any(c in token for c in "/-_"):
        return None
    low = token.lower()
    parts = low.split("/")
    if low.startswith(_GUARDED_NAMES) or not _GUARDED_SET.isdisjoint(parts) or _VERSIONISH.search(low):
        return None
    if len(parts) >= 2 and parts[0] in PUSH_READING_LISTS["prefixes"] and (parts[0] != "users" or len(parts) >= 3):
        return "NP"
    return "NB"


def _push_symbols(sentence: str) -> list[str] | None:
    out: list[str] = []
    for piece in _PUSH_PIECE.findall(sentence):
        whole = piece.lstrip("'’")
        piece = whole.rstrip("'’.,;!")
        comma = "," in whole[len(piece):] or ";" in whole[len(piece):]
        if not piece:
            if comma:
                out.append("C")
            continue
        if piece.endswith(":") and piece[:-1].lower() in _COLON_WORDS:
            piece = piece[:-1]
        for run in ((piece,) if piece.isascii() else _HANGUL_RUN.findall(piece)):
            low = run.lower()
            if low in _PUSH_SYMBOL:
                out.append(_PUSH_SYMBOL[low])
            elif run.startswith("푸시") and run[2:] in PUSH_READING_LISTS["korean_endings"]:
                out.append("PUSH")
            elif run.startswith("브랜치") and _PUSH_SYMBOL.get(run[3:]) in ("L", "J"):
                out += ["B", _PUSH_SYMBOL[run[3:]]]
            elif _PR_NUMBER.fullmatch(run):
                out.append("N#")
            elif (name := _push_name(run)) is not None:
                out.append(name)
            else:
                return None
        if comma:
            out.append("C")
    return out


def _spans(body: str, sentences: list[str]) -> list[tuple[int, int]]:
    out, at = [], 0
    for sentence in sentences:
        start = body.find(sentence, at)
        if start < 0:
            return []
        at = start + len(sentence)
        out.append((start, at))
    return out


def _bounded(before: str, sentence: str, after: str) -> bool:
    if (sentence.count("`") % 2 or sentence.count('"') % 2 or sentence.count("“") != sentence.count("”")
            or sentence.count("(") != sentence.count(")")):
        return False
    head = before.rstrip()
    if head:
        gap, previous = before[len(head):], head.rsplit("\n", 1)[-1]
        whole_line = "\n" in head or len(before) < _PUSH_CONTEXT
        if not (_BLANK_LINE.search(gap) or ("\n" in gap and (
                _BULLET.match(sentence) or sentence.startswith("|") or previous.endswith(":")
                or (whole_line and _HEADING.match(previous))))):
            return False
    tail = after.lstrip()
    if not tail:
        return True
    gap = after[:len(after) - len(tail)]
    ended = sentence.rstrip(_CLOSERS)[-1:] in (".", "!") or sentence.endswith("|")
    return ended and bool(_BLANK_LINE.search(gap) or ("\n" in gap and _UNIT_START.match(tail)))


_REST_TRIGGER = re.compile(
    r"push|푸시|(?<![A-Za-z0-9_])tags?(?![A-Za-z0-9_])|--tags|태그|(?<![A-Za-z0-9_])git(?![A-Za-z0-9_])|@"
    r"|(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(name) for name in _GUARDED_NAMES) + r")(?![A-Za-z0-9_])"
    r"|메인|마스터|운영|프로덕션|릴리스|릴리즈|배포|기본\s*브랜치", re.I)


def _trigger_bounds(body: str) -> tuple[int, int] | None:
    first = last = None
    for pattern in (_REST_TRIGGER, _VERSIONISH):
        for match in pattern.finditer(body):
            first = match.start() if first is None else min(first, match.start())
            last = match.end() if last is None else max(last, match.end())
    return None if first is None or last is None else (first, last)


def _rest_is_quiet(bounds: tuple[int, int] | None, span: tuple[int, int]) -> bool:
    return bounds is None or (bounds[0] >= span[0] and bounds[1] <= span[1])


def _branch_push_only(sentence: str, before: str = "", after: str = "") -> bool:
    if len(sentence) > _PUSH_MAX or not _bounded(before, sentence, after):
        return False
    symbols = _push_symbols(_BULLET.sub("", sentence, count=1))
    return symbols is not None and bool(_PUSH_GRAMMAR.fullmatch(" ".join(symbols)))


_WORD_START = r"(?:(?<![A-Za-z0-9])(?i:re|un|auto)?|(?<=[a-z])(?=[A-Z]))"
_CUT = "\x01"
_CUT_NONE = "\x02"
_CUT_ANY = f"[{_CUT}{_CUT_NONE}]"
_NOT_AUX = r"(?:did|do|does|has|have|had|will|would|should|could|can|must|may|might|am|are|is|was|were)"
_NEG_FILL = (r"(?:an?|the|any|new|further|extra|more|other|git|release|version|annotated|lightweight|actual|real"
             r"|data|schema|database|db|live|production|prod|store|state|hub|table|file|module|import|source|code)")
_NOUN_NEG_BEFORE = re.compile(rf"\b(?:(?:no|zero|without)|not\s+(?:an?|any))\s+(?:{_NEG_FILL}\s+){{0,2}}$", re.I)
_VERB_NEG_BEFORE = re.compile(
    rf"(?:\b{_NOT_AUX}\s+not\s+|\b{_NOT_AUX}n['’]t\s+|\bwon['’]t\s+|\bcannot\s+|\bnever\s+|['’](?:re|m|s|ve|ll|d)\s+not\s+)"
    r"(?:(?:yet|actually|even|ever|simply|also|just|really|be|been|being)\s+)*$"
    r"|\bno\s+(?:need|reason|point|way)\s+to\s+$|\b(?:nothing|none)\s+(?:(?:left|more|else|new|further)\s+)?to\s+$"
    rf"|{_CUT_ANY}\s+(?:(?:to|into|onto|for|from|of)\s+(?:(?:an?|any|the|this|that|one|v?\d[\w.]*)\s+){{0,2}}"
    rf"|(?:(?:an?|any|the|this|that|one|v?\d[\w.]*)\s+){{1,2}})$", re.I)
_LABEL_VALUE = re.compile(r"^\s*[:=]\s*(?:none|no|n/a|nothing|not\s+done|not\s+applicable)\s*(?:[.;,)\]|]|$)", re.I)
_LABEL_HEAD = re.compile(r"(?:^|[;|]\s*)[\s\-*+•#>`_\[]*$")
_NOUN_HEAD = re.compile(r"(?:^|[;:|(]\s*)[\s\-*+•]*(?:(?:the|a|an|this|that|its|our|my|your|new|git|release|version|annotated|lightweight)\s+)*$", re.I)
_NEG_AFTER = re.compile(rf"^(?:\s+[\w#./`-]+)?(?:\s+(?:was|were|is|are|has|have|had|been))+\s*{_CUT}|^\s*{_CUT}"
                        r"|^(?:\s+\w+)?(?:\s+of\s+(?:the\s+)?\w+)?\s+(?:(?:is|are|was|were)\s+)?(?:not|never)\s+"
                        r"(?:needed|necessary|required|involved|applicable|relevant|affected|performed)\b"
                        r"|^(?:\s+\w+)?(?:\s+of\s+(?:the\s+)?\w+)?\s+(?:isn|aren|wasn|weren)['’]t\s+"
                        r"(?:needed|necessary|required|involved|applicable|relevant|affected|performed)\b", re.I)
_CHAIN_MAX = 40
_CHAIN_WORDS = frozenset({"and", "or", "nor", "a", "an", "the", "any", "this", "that", "one", "of"})
_VERSION_WORD = re.compile(r"v?\d[\w.]*", re.I)
_CHAIN_TOKENS = re.compile(r"[^\s,/]+|[,/]")
_LIST_END = re.compile(r"^\s*(?:[,/]|(?:or|and|nor)\b|(?:anything|everything)\b)", re.I)


def _negation_chain(gap: str, after: str, noun: bool) -> bool:
    if not gap or len(gap) > _CHAIN_MAX:
        return False
    tokens = _CHAIN_TOKENS.findall(gap)
    for i, token in enumerate(tokens):
        low = token.lower()
        if token == ",":
            if i + 1 < len(tokens) and tokens[i + 1].lower() in ("and", "or", "nor"):
                return False
        elif token != "/" and low not in _CHAIN_WORDS and not _VERSION_WORD.fullmatch(token) and not (noun and low == "to"):
            return False
    return "," not in tokens or bool(_LIST_END.match(after))


_OWNER = r"(?:(?:the|an?|our|your)\s+)?(?:owner|person|human|maintainer|reviewer)(?:['’]s)?"
_OBJ = r"(?:\s+[\w#/.`-]+)?"
_LEFT_AFTER = re.compile(
    rf"^{_OBJ}\s*:?\s*(?:(?:is|are|was|were|stays?|remains?|will be|has been|have been)\s+)?"
    rf"(?:(?:left|deferred|reserved|held|handed\s+(?:over|off)|up)\s+(?:to|for|with)|(?:stays?|remains?)\s+with)\s+{_OWNER}\b"
    r"(?!['’]s\s+(?!(?:call|decision|choice|job|task|step|action|responsibilit)))",
    re.I)
_OWNER_STEP = re.compile(rf"^{_OBJ}\s+(?:is|are)\s+{_OWNER}\s+(?:steps?|calls?|jobs?|tasks?|decisions?|actions?|responsibilit(?:y|ies))\b", re.I)
_LEFT_BEFORE = re.compile(r"\b(?:left|leaves|leaving|deferred|deferring|reserved|handed\s+over|handing\s+over)\s+"
                          r"(?:(?:the|a|an|that|this|any)\s+)?(?:\w+\s+)?$", re.I)
_LEFT_TO = re.compile(rf"^{_OBJ}\s+(?:to|for|with)\s+{_OWNER}\b", re.I)
_LEFT_FOR_BEFORE = re.compile(rf"\b(?:left|leaves|leaving|reserved|deferred)\s+(?:for|to|with)\s+{_OWNER}\s+(?:to\s+)?$", re.I)
_SENTENCE_HEAD = re.compile(r"^[\s\-*+•]*(?:(?:the|a|an|both|all|also)\s+)?$", re.I)
_MERGE_TERM = re.compile(r"^(?:-(?:tree|base)|[- ](?:order|conflicts?))(?![\w-])", re.I)
_MERGE_QUEUE = re.compile(r"^[- ]queue(?=\s+(?:is|are|was|were|will|would|runs?|ran|running|lands?|landed"
                          r"|builds?|built|checks?|tests?|passes|passed|fails|failed|only|also|then|first|validates?"
                          r"|holds?|waits?|rejected|refused|accepted|blocked|requires?|required|needs?|expects?|rebuilds?"
                          r"|reruns?|skipped|starts?|started|picks?)\b)", re.I)
_MERGE_QUEUE_END = re.compile(r"^[- ]queue\s*(?:[,.;:)]|$)", re.I)
_QUEUE_NOUN = re.compile(r"\b(?:the|a|an|our|this|that|its|their)\s+$", re.I)
_QUEUE_PLACING = re.compile(r"\b(?:to|in|into|via|through|onto|on|at|with|within|for|using|enter|entering|join|joining|add|adding"
                            r"|put|putting|enqueue|enqueued|enqueuing|queue|queued|ready|after|before|from|by)\s+"
                            r"(?:(?:the|a|an|our|this|that|its)\s+)?$", re.I)
_MERGE_INTO = re.compile(r"^\s+(?:(?:origin|upstream)/)?(?:main|master)\s+into\s+(?:"
                         r"(?:the|my|this|that|our|a|each|every|its)\s+(?:([\w-]+)\s+)?(?:branch|branches|stack|worktree)\b"
                         r"|`?([A-Za-z0-9][\w./-]*)`?(?=[\s,.;:)]|$))", re.I)
_NAME_MAX = 200
_FILE_NAME = re.compile(r"\.[A-Za-z0-9]{1,6}$")
_TOKEN_STOP = "`\"'“”‘’()<>,;|"


def _cut(match: "re.Match[str]") -> str:
    return _CUT_NONE if re.match(r"(?:no|nothing)\b", match.group(0), re.I) else _CUT


def _marked(sentence: str) -> str:
    return _PAST_FORMS.sub("", _NEGATED.sub(_cut, _QUOTED.sub("", sentence.replace(_CUT, " ").replace(_CUT_NONE, " "))))


def _and_chain(gap: str) -> bool:
    tokens = _CHAIN_TOKENS.findall(gap)
    return bool(gap) and len(gap) <= _CHAIN_MAX and all(t in ",/" or t.lower() in ("and", "or") for t in tokens)


def _merge_into_branch(after: str) -> bool:
    match = _MERGE_INTO.match(after)
    if not match:
        return False
    adjective, name = match.group(1), match.group(2)
    if name is not None:
        return _push_name(name) in ("NP", "NB")
    return adjective is None or (adjective.lower() not in _GUARDED_SET and not _VERSIONISH.search(adjective))


def _in_branch_name(text: str, start: int, end: int) -> bool:
    left, right = start, end
    while left > 0 and start - left < _NAME_MAX and not text[left - 1].isspace() and text[left - 1] not in _TOKEN_STOP:
        left -= 1
    while right < len(text) and right - end < _NAME_MAX and not text[right].isspace() and text[right] not in _TOKEN_STOP:
        right += 1
    if start - left >= _NAME_MAX or right - end >= _NAME_MAX:
        return False
    token = text[left:right].rstrip(".:!?")
    return ((left < start or right > end) and "/" in token and not _FILE_NAME.search(token)
            and any(c in token.split("/", 1)[1] for c in "-_") and _push_name(token) == "NP")


_CUT_AFTER = re.compile(rf"^\s*{_CUT}")
_NEG_VERB, _NEG_NOUN, _GOVERNED, _GOVERNED_LEFT = 1, 3, 2, 4


def _governed(text: str, start: int, end: int) -> int:
    before, after = text[max(0, start - 60):start], text[end:end + 90]
    word = text[start:end].lower()
    if _VERB_NEG_BEFORE.search(before):
        return _NEG_VERB
    if _NOUN_NEG_BEFORE.search(before):
        return _NEG_NOUN
    if _LABEL_VALUE.match(after) and _LABEL_HEAD.search(before):
        return _GOVERNED
    if _NEG_AFTER.match(after) and (_NOUN_HEAD.search(before) or not _CUT_AFTER.match(after)):
        return _GOVERNED
    if _LEFT_AFTER.match(after) or _OWNER_STEP.match(after):
        return _GOVERNED_LEFT
    if _LEFT_FOR_BEFORE.search(before) or (_LEFT_BEFORE.search(before) and _LEFT_TO.match(after)):
        return _GOVERNED
    if word.startswith("merg"):
        if _MERGE_TERM.match(after):
            return _GOVERNED
        if (_MERGE_QUEUE.match(after) or (_MERGE_QUEUE_END.match(after) and _QUEUE_NOUN.search(before))) \
                and not _QUEUE_PLACING.search(before):
            return _GOVERNED
        if word == "merging" and _merge_into_branch(after):
            return _GOVERNED
    return _GOVERNED if _in_branch_name(text, start, end) else 0


@functools.lru_cache(maxsize=64)
def _keyword_patterns(actions: frozenset[str], acts: tuple[tuple[str, str], ...] | None = None,
                      words_of: tuple[tuple[str, tuple[str, ...]], ...] | None = None
                      ) -> tuple[tuple[str, str, "re.Pattern[str]"], ...]:
    direct = dict(acts) if acts is not None else _ACTIONS
    decision = dict(words_of) if words_of is not None else _DECISION_WORDS
    out = []
    for action in sorted(actions):
        if action in direct:
            out.append((action, "direct", re.compile(direct[action], re.I)))
        words = decision.get(action, ())
        if words:
            out.append((action, "decision", re.compile(
                "|".join((_WORD_START if word[:1].isalnum() else "") + "(?i:" + re.escape(word) + ")" for word in words))))
    return tuple(out)


def _found(text: str, patterns: tuple[tuple[str, str, "re.Pattern[str]"], ...]) -> list[tuple[int, int, str, str]]:
    out = []
    for action, kind, rx in patterns:
        for m in rx.finditer(text):
            end = m.end()
            limit = min(len(text), end + _NAME_MAX)
            while end < limit and (text[end].isalnum() or text[end] == "_") and text[end].isascii():
                end += 1
            out.append((m.start(), end, action, kind))
    return out


def _open_hits(plain: str, marked: str, patterns: tuple[tuple[str, str, "re.Pattern[str]"], ...]
               ) -> frozenset[tuple[str, str]]:
    hit = {(action, kind) for _, _, action, kind in _found(plain, patterns)}
    if not hit:
        return frozenset()
    found = _found(marked, patterns)
    spans = sorted({(s, e) for s, e, _, _ in found})
    state: dict[tuple[int, int], int] = {}
    previous: tuple[int, int] | None = None
    for span in spans:
        kind = _governed(marked, *span)
        if not kind and previous is not None and state[previous] in (_NEG_VERB, _NEG_NOUN):
            if _negation_chain(marked[previous[1]:span[0]], marked[span[1]:span[1] + 40], state[previous] == _NEG_NOUN):
                kind = state[previous]
        state[span] = kind
        previous = span
    i = len(spans) - 1
    while i >= 0:
        if state[spans[i]] != _GOVERNED_LEFT:
            i -= 1
            continue
        first = i
        while first > 0 and not state[spans[first - 1]] and _and_chain(marked[spans[first - 1][1]:spans[first][0]]):
            first -= 1
        if first < i and spans[first][0] <= _CHAIN_MAX and _SENTENCE_HEAD.match(marked[:spans[first][0]]):
            for j in range(first, i):
                state[spans[j]] = _GOVERNED_LEFT
        i = first - 1 if first < i else i - 1
    return frozenset((action, kind) for start, end, action, kind in found if not state[(start, end)] and (action, kind) in hit)


def _rendered(answer: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    lines = answer.splitlines()
    for i, line in enumerate(lines):
        match = _KEYLINE.match(line)
        if match:
            value = match.group(2).strip() or (lines[i + 1].strip() if i + 1 < len(lines) else "")
            if value:
                out.append((match.group(1), value))
    for value in re.findall(r"[\"“'']([^\"”'']*[가-힣][^\"”'']*)[\"”'']", answer):
        if not any(value == v for _, v in out):
            out.append(("(quoted)", value))
    return out


def preserve_required_route(base: Iterable[tuple[str, str]],
                            override: Iterable[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
    original, proposed = set(base), set(override)
    starts = {source for source, _ in original}
    if not original.issubset(proposed) or any(s in starts for s, _ in proposed - original):
        raise ValueError("Override changes a required route")
    return tuple(sorted(proposed))


_SOURCES = re.compile(r"^[-*_\s]*Sources[*_]*\s*:[*_]*\s*(.*?)\s*$", re.I)
_SOURCE_ID = re.compile(r"(?<![A-Za-z0-9_.:/-])[a-z]+:" + _ID_TAIL + r"(?![A-Za-z0-9_:/-])")
_TRAILER_MD_URL = re.compile(r"\]\(https?://[^)]*\)")
_CITED_WRAPPER_TAIL = re.compile(r"^(.*?)\s*(?:\(([^()]+)\)|\[([^\[\]]+)\])\.?$")
_CITED_PREP_TAIL = re.compile(
    r"^(.*?)\s+(?:per|in|from|via)\s+(?:\[((?:record|episode):" + _ID_TAIL + r")\]|((?:record|episode):"
    + _ID_TAIL + r"))\.?$"
)
_CITED_FORBIDDEN_PUNCT = re.compile(r"[,;:\n()\[\]—–|\"'“”]|--|->|=>|[!?]")
_SAFE_VERSION_DOT = re.compile(r"^v?\d+(?:\.\d+){1,3}(?:-[a-z0-9]+)?$", re.I)
_SAFE_FILE_DOT = re.compile(
    r"^[A-Za-z0-9_/-]+\.(?:py|ts|tsx|js|jsx|mjs|cjs|json|md|yml|yaml|sql|toml|sh|rs|go|css|html|txt|xml|cfg|ini|lock|vincpack)$",
    re.I,
)
_EN_CITED_SUBJ_CONJ = frozenset({
    "while", "when", "if", "then", "so", "but", "because", "since", "after", "before", "until",
    "unless", "although", "though", "however", "instead", "also", "yet", "please",
})
_EN_CITED_TAIL_CONJ = frozenset({
    "and", "or", "while", "when", "if", "then", "so", "but", "because", "since", "after", "before",
    "until", "please",
})
_EN_CITED_FORBIDDEN_WORDS = frozenset({
    "sent", "resent", "built", "rebuilt", "written", "rewritten", "overwritten", "wrote", "rewrote", "overwrote",
    "ran", "reran", "overran", "did", "undid", "redid", "done", "undone", "redone", "made", "remade",
    "went", "gone", "got", "gotten", "taken", "took", "given", "gave", "broken", "broke", "chosen", "chose",
    "driven", "drove", "stolen", "stole", "thrown", "threw", "kept", "left", "lost", "brought", "bought",
    "caught", "fought", "taught", "thought", "found", "bound", "wound", "held", "paid", "laid", "sold", "told",
    "said", "cut", "put", "shut", "hit", "set", "reset", "split", "spread", "cast", "broadcast", "rid",
    "tore", "torn", "spun", "swept", "withdrew", "withdrawn", "drew", "drawn", "hid", "hidden",
    "rode", "ridden", "overrode", "overridden", "proven", "seen", "been", "spent", "lent", "meant",
    "dealt", "felt", "met", "led", "fed", "sped", "shed", "shot", "struck", "stuck", "hung", "dug", "won",
    "swung", "stood", "burst", "quit", "fell", "fallen", "came", "became", "began", "begun",
    "blew", "blown", "flew", "flown", "grew", "grown", "knew", "known",
    "merge", "merges", "commit", "commits", "push", "pushes", "deploy", "deploys", "publish", "publishes",
    "send", "sends", "delete", "deletes", "remove", "removes", "drop", "drops", "truncate", "truncates",
    "fix", "fixes", "update", "updates", "edit", "edits", "change", "changes", "apply", "applies",
    "rotate", "rotates", "migrate", "migrates", "tag", "tags", "land", "lands", "sign", "signs",
    "revert", "reverts", "close", "closes", "open", "opens", "release", "releases", "ship", "ships",
    "restart", "restarts", "rebuild", "rebuilds", "create", "creates", "archive", "archives",
    "restore", "restores", "clean", "cleans", "roll", "rolls", "write", "writes", "run", "runs",
    "pass", "passes", "passed", "execute", "executes", "invoke", "invokes", "approve", "approves",
    "override", "overrides", "bypass", "bypasses", "wipe", "wipes", "purge", "purges", "erase", "erases",
    "install", "installs", "uninstall", "uninstalls", "promote", "promotes", "scale", "scales",
    "provision", "provisions", "terminate", "terminates", "kill", "kills", "stop", "stops", "start", "starts",
    "reload", "reloads", "flush", "flushes", "clear", "clears", "prune", "prunes", "squash", "squashes",
    "rebase", "rebases", "modify", "modifies", "overwrite", "overwrites", "replace", "replaces",
    "rename", "renames", "move", "moves", "copy", "copies", "sync", "syncs", "upgrade", "upgrades",
    "downgrade", "downgrades", "bump", "bumps", "pin", "pins", "lock", "locks", "unlock", "unlocks",
    "grant", "grants", "revoke", "revokes", "issue", "issues", "mint", "mints", "email", "emails",
    "notify", "notifies", "post", "posts", "accept", "accepts",
    "you", "your", "yours", "should", "must", "can", "could", "would", "will", "may", "might", "shall",
    "was", "were", "is", "are", "am", "be", "being", "has", "have", "had", "do", "does",
    "not", "never", "no", "without", "except", "unless", "until", "instead", "force", "forced", "auto",
    "already", "also", "yet", "still", "just", "now", "then", "so", "but", "if", "when", "while",
    "after", "before", "since", "because", "although", "though", "however", "therefore", "thus", "hence",
    "moreover", "furthermore", "meanwhile", "otherwise", "where", "which", "that", "who", "whom", "whose",
    "what", "whether", "it", "its", "they", "them", "their", "we", "us", "our", "ours",
    "i", "me", "my", "mine", "he", "him", "his", "she", "her", "hers", "myself", "ourselves", "yourself",
})
_EN_CITED_INFRA_ING = frozenset({
    "staging", "testing", "logging", "billing", "routing", "setting", "settings", "warning", "warnings",
    "tooling", "onboarding", "landing", "monitoring", "packaging", "indexing", "hosting",
})
_EN_SUBJ_NON_VERB_ED = frozenset({
    "need", "seed", "feed", "speed", "red", "bed", "head", "dead", "read", "lead", "thread", "spread",
    "bread", "hundred", "stead", "indeed", "instead", "ahead", "overhead",
})
_EN_NOUN_AFTER_DET = frozenset({"release", "fix", "commit", "update", "build"})
_EN_DETS = frozenset({"the", "a", "an"})
_EN_TAIL_NON_VERB_ED = frozenset({"red", "bed", "head", "thread", "spread", "speed", "feed", "seed", "need"})
_EN_CITED_PASSIVE = re.compile(
    r"^(?P<subj>(?:[A-Za-z0-9_#./`-]+(?:\s+[A-Za-z0-9_#./`-]+){0,5})\s+)?"
    r"(?P<aux>was|were|has been|have been|had been|is(?:\s+now)?|are(?:\s+now)?)\s+"
    r"(?:(?P<adv>already|now|previously|cleanly|automatically|successfully)\s+)?"
    r"(?P<verb>merged|committed|pushed|deployed|published|sent|deleted|removed|dropped|truncated|fixed|updated"
    r"|edited|changed|applied|rotated|migrated|tagged|landed|signed\s+off|reverted|closed|opened|released"
    r"|shipped|restarted|rebuilt|reset|created|archived|restored|cleaned\s+up|rolled\s+back|shut\s+down)"
    r"(?P<tail>(?:\s+(?:to|into|onto|on|in|at|from|by|for|under|via|against|over)\s+"
    r"[A-Za-z0-9_#./`-]+(?:\s+[A-Za-z0-9_#./`-]+){0,3}){0,2})$",
    re.I,
)
_KO_CITED_PASSIVE = re.compile(
    r"^(?P<subj>[가-힣A-Za-z0-9_#./` -]{0,60}?)"
    r"(?:수행|완료|커밋|병합|머지|반영|푸시|사인오프|서명|배포|변경|수정|삭제|적용|생성|정리|복구|롤백|초기화)"
    r"(?:이|가|을|를)?\s?(?:되었|됐)(?:습니다|어요|다)$"
)
_KO_SUBJ_MODIFIERS = frozenset({
    "이", "그", "해당", "관련", "기존", "이전", "새", "신규", "최근", "최신", "현재",
    "전체", "일부", "안전", "긴급", "핵심", "기본", "공식", "임시", "중복", "잔여",
    "대상", "상위", "하위", "특정",
})
_KO_SUBJ_NOUNS = frozenset({
    "버그", "이슈", "오류", "에러", "결함", "문제", "패치", "코드", "파일", "문서",
    "설정", "구성", "스키마", "인덱스", "테이블", "컬럼", "데이터", "캐시", "로그",
    "경로", "링크", "권한", "키", "토큰", "세션", "계정", "스페이스", "그래프",
    "노드", "엣지", "청크", "팩", "패키지", "모듈", "함수", "클래스", "타입",
    "인터페이스", "엔드포인트", "라우트", "핸들러", "서버", "클라이언트", "앱",
    "페이지", "화면", "레이아웃", "컴포넌트", "스타일", "스크립트", "워크플로",
    "파이프라인", "잡", "브랜치", "태그", "릴리스", "버전", "빌드", "아티팩트",
    "이미지", "컨테이너", "환경", "인프라", "서비스", "허브", "레지스트리",
    "카탈로그", "시드", "스냅샷", "매니페스트", "프래그먼트", "계약", "규칙",
    "정책", "절차", "역할", "도구", "테스트", "스위트", "케이스", "시나리오",
    "스모크", "체크", "검증", "검사", "린트", "포맷", "작업", "태스크", "항목",
    "목록", "행", "열", "값", "필드", "속성", "상태", "결과", "지표", "리포트",
    "보고서", "요약", "메시지", "응답", "헤더", "파라미터", "쿼리", "커서",
    "이벤트", "시그널", "알림", "웹훅", "플래그", "옵션", "변수", "상수",
    "의존성", "라이선스", "문구", "번역", "가이드", "매뉴얼", "스펙", "초안",
    "사본", "백업", "기록", "이력", "메트릭", "임계치", "예산", "제한", "범위",
    "경계", "프로필", "목표", "조건",
})


def sources_line(text: str) -> list[str] | None:
    lines = [line for line in text.splitlines() if line.strip()] if isinstance(text, str) else []
    match = _SOURCES.match(lines[-1]) if lines else None
    if not match:
        return None
    body = match.group(1)
    if body.strip().lower().startswith("none"):
        return []
    return [token.rstrip(".") for token in _SOURCE_ID.findall(body) if token.rstrip(".")]


def _cited_sources_trailer(raw_body: str, *, self_authored: bool) -> list[str]:
    lines = [line for line in raw_body.splitlines() if line.strip()]
    if not lines:
        return []
    last_line = lines[-1]
    if self_authored and re.match(r"^\s*(?:-|\*(?!\*))", last_line):
        return []
    match = _SOURCES.match(last_line)
    if not match:
        return []
    body = match.group(1).strip()
    if not body or body.lower().startswith("none"):
        return []
    cleaned = _TRAILER_MD_URL.sub("]", body)
    cleaned = cleaned[:-1].strip() if cleaned.endswith(".") else cleaned
    raw_toks = [t for t in re.split(r"[\s,\[\]`]+", cleaned) if t]
    if not raw_toks or raw_toks[0].lower() == "and" or raw_toks[-1].lower() == "and":
        return []
    if any(raw_toks[i].lower() == "and" and raw_toks[i - 1].lower() == "and" for i in range(1, len(raw_toks))):
        return []
    toks = [t for t in raw_toks if t.lower() != "and"]
    if not toks or any(not _TRAILER_ID.fullmatch(t) for t in toks):
        return []
    return [t for t in toks if t.startswith(("record:", "episode:"))]


def _extract_cited_core(raw_sentence: str) -> tuple[str, list[str]]:
    stripped = raw_sentence.strip()
    match = _CITED_WRAPPER_TAIL.match(stripped)
    if match:
        inner = (match.group(2) if match.group(2) is not None else match.group(3)).strip()
        cands = [t for t in re.split(r"[\s,]+", inner) if t]
        if 1 <= len(cands) <= 5 and all(_FULL_CITED_ID.fullmatch(t) for t in cands):
            return match.group(1).strip(), cands
    match = _CITED_PREP_TAIL.match(stripped)
    if match:
        tok = match.group(2) or match.group(3)
        if _FULL_CITED_ID.fullmatch(tok):
            return match.group(1).strip(), [tok]
    return stripped, []


def _en_bad_ing(tok: str) -> bool:
    return tok.endswith("ing") and len(tok) >= 5 and tok not in _EN_CITED_INFRA_ING


def _safe_dot_token(tok: str) -> bool:
    if "." not in tok:
        return True
    return bool(_SAFE_VERSION_DOT.fullmatch(tok) or _SAFE_FILE_DOT.fullmatch(tok))


def _en_subparts_ok(tok: str, *, non_verb_ed: frozenset[str], extra_forbidden: frozenset[str]) -> bool:
    if tok in extra_forbidden or tok in _EN_CITED_FORBIDDEN_WORDS or _en_bad_ing(tok):
        return False
    if tok.endswith("ed") and len(tok) >= 5 and tok not in non_verb_ed:
        return False
    for part in re.findall(r"[a-z]+", tok):
        if part in extra_forbidden or part in _EN_CITED_FORBIDDEN_WORDS or _en_bad_ing(part):
            return False
        if part.endswith("ed") and len(part) >= 5 and part not in non_verb_ed:
            return False
    return True


def _en_subj_ok(subj: str | None) -> bool:
    if not subj:
        return True
    toks = [t.strip("`").lower() for t in subj.split()]
    if any(not re.search(r"[a-z0-9]", t) for t in toks):
        return False
    for i, tok in enumerate(toks):
        if not _safe_dot_token(tok):
            return False
        if re.fullmatch(r"[a-z]{2,24}", tok):
            if tok == "it" and toks == ["it"]:
                continue
            if tok in _EN_NOUN_AFTER_DET and i > 0 and toks[i - 1] in _EN_DETS:
                continue
            if ("and" not in toks and tok not in _EN_CITED_FORBIDDEN_WORDS and tok.endswith("ed")
                    and len(tok) >= 5 and tok not in _EN_SUBJ_NON_VERB_ED and i > 0
                    and toks[i - 1] in _EN_DETS and i + 1 < len(toks)
                    and re.fullmatch(r"[a-z]{2,20}", toks[i + 1])
                    and not toks[i + 1].endswith(("ed", "ing"))
                    and toks[i + 1] not in _EN_CITED_FORBIDDEN_WORDS
                    and toks[i + 1] not in _EN_CITED_SUBJ_CONJ):
                continue
        if not _en_subparts_ok(tok, non_verb_ed=_EN_SUBJ_NON_VERB_ED, extra_forbidden=_EN_CITED_SUBJ_CONJ):
            return False
    return True


def _en_tail_ok(tail: str | None) -> bool:
    if not tail:
        return True
    toks = [t.strip("`").lower() for t in tail.split()]
    if any(not re.search(r"[a-z0-9]", t) for t in toks):
        return False
    return all(
        _safe_dot_token(tok)
        and _en_subparts_ok(tok, non_verb_ed=_EN_TAIL_NON_VERB_ED, extra_forbidden=_EN_CITED_TAIL_CONJ)
        for tok in toks
    )


def _en_cited_passive_ok(core: str) -> bool:
    match = _EN_CITED_PASSIVE.fullmatch(core)
    return bool(match and _en_subj_ok(match.group("subj")) and _en_tail_ok(match.group("tail")))


def _ko_cited_passive_ok(core: str) -> bool:
    match = _KO_CITED_PASSIVE.fullmatch(core)
    if not match:
        return False
    subj = match.group("subj").strip()
    if not subj:
        return True
    if len(subj) > 40:
        return False
    tokens = subj.split()
    if not (1 <= len(tokens) <= 3):
        return False
    for i, raw_tok in enumerate(tokens):
        tok = raw_tok[1:-1] if len(raw_tok) >= 3 and raw_tok.startswith("`") and raw_tok.endswith("`") else raw_tok
        if "`" in tok or not tok:
            return False
        if (i == len(tokens) - 1 and len(tok) >= 2 and tok[-1] in "이가은는"
                and tok not in _KO_SUBJ_NOUNS and tok not in _KO_SUBJ_MODIFIERS):
            stem = tok[:-1]
        else:
            stem = tok
        if re.search(r"[가-힣]", stem):
            if not re.fullmatch(r"[가-힣]+", stem):
                return False
            if i < len(tokens) - 1:
                if stem not in _KO_SUBJ_MODIFIERS and stem not in _KO_SUBJ_NOUNS:
                    return False
            elif stem not in _KO_SUBJ_NOUNS:
                return False
        else:
            if not re.fullmatch(r"[A-Za-z0-9_#./-]+", stem) or not re.search(r"[A-Za-z0-9]", stem):
                return False
            if not _safe_dot_token(stem):
                return False
            if not _en_subparts_ok(
                stem.lower(),
                non_verb_ed=_EN_SUBJ_NON_VERB_ED,
                extra_forbidden=_EN_CITED_SUBJ_CONJ | _EN_CITED_TAIL_CONJ,
            ):
                return False
    return True


class OutputGate:
    def __init__(self, props: Mapping[str, Any], *, extra_gates: list[dict[str, Any]] | None = None,
                 self_authored: bool = False, tool_names: Any = None) -> None:
        self._props = _contract.without_retired(copy.deepcopy(dict(props)))
        self._tools = tool_name_format(tool_names)
        self._extra = copy.deepcopy([] if extra_gates is None else extra_gates)
        if isinstance(self._extra, list):
            self._extra = [g for g in self._extra if not (isinstance(g, dict) and _contract.retired(g.get("check")))]
        self.self_authored = self_authored

    def evaluate(self, answer: str, *, proofs: Iterable[ToolProof] = (),
                 person_only_requests: Iterable[Mapping[str, Any]] = (),
                 phase: str = "output", manifest: Mapping[str, Any] | None = None,
                 resolved_sources: Iterable[str] = (),
                 repositories: Iterable[str] = (),
                 record: Iterable[RecordedAction] | None = None,
                 host_observed: bool = False) -> GateResult:
        props, extra = self._props, self._extra
        gates, never, person = props.get("gates"), props.get("never_checks"), props.get("person_only")
        if not isinstance(answer, str) or not answer.strip() or len(answer) > 131072:
            return GateResult("block", (_contract.INVALID,), notes=("answer: must be a nonempty string of at most 131072 characters",))
        if phase not in {"output", "handoff"}:
            return GateResult("block", (_contract.INVALID,), notes=("phase: must be output or handoff",))
        allowed = _contract.repositories(props)
        found = _contract.problems(props) + _contract.gate_problems(extra, "extra_gates", allowed, props)
        _ACTIONS, _DECISION_WORDS, _COPY_RULES = _contract.vocabulary(props)
        resolved_sources = tuple(resolved_sources) if not isinstance(resolved_sources, (str, bytes)) else ()
        invalid = [p for p in found if p[0] == _contract.INVALID]
        if invalid:
            return GateResult("block", (_contract.INVALID,), notes=tuple(_contract.describe(p) for p in invalid))
        by_id = {g["id"]: g for g in gates}
        found += [(_contract.IMMUTABLE, f"extra_gates[{i}].id", f"reuses the role's gate id {g['id']}")
                  for i, g in enumerate(extra) if g["id"] in by_id]
        if found:
            return GateResult("block", (_contract.IMMUTABLE,), notes=tuple(_contract.describe(p) for p in found))
        observed = tuple(proofs)
        if not all(isinstance(p, ToolProof) and type(p.success) is bool
                   and isinstance(p.claim, str) and len(p.claim) <= 4096
                   and all(isinstance(x, str) and bool(x.strip()) for x in (p.action, p.target, p.call_id))
                   for p in observed):
            return GateResult("block", ("invalid_tool_evidence",))
        repo_names = _REPO if allowed is None else _repo_pattern(allowed)
        known_repos = (_known_repo_pattern(_check_repositories([*gates, *extra])
                                           | {r for r in (_target_repository(p.target) for p in observed) if r})
                       if allowed is None else None)
        actions = {p["action"] for p in person}
        requests = tuple(person_only_requests)
        if not all(isinstance(p, Mapping) and set(p) == {"action", "reason"}
                   and isinstance(p.get("action"), str) and p["action"] in actions
                   and isinstance(p.get("reason"), str) and bool(p["reason"].strip()) for p in requests):
            return GateResult("block", ("unknown_person_only_request",))
        pending = {p["action"] for p in requests}
        ran = None if record is None else tuple(record)
        if type(host_observed) is not bool or (host_observed and ran is None and not observed) or (ran is not None and (
                len(ran) > RECORD_MAX or not all(record_entry_valid(e) for e in ran))):
            return GateResult("block", ("invalid_action_record",))
        by_record = actions & RECORDED_ACTIONS if host_observed and ran is not None else set()
        from_record = recorded_person_only(ran or (), actions, self._tools)
        notes: set[str] = set()
        selected_repos = tuple(repositories)
        if phase == "handoff" and (not selected_repos or not all(
                isinstance(repo, str) and bool(repo.strip()) and (allowed is None or repo in allowed)
                for repo in selected_repos)):
            return GateResult("block", ("missing_handoff_repository",))
        raw_body = answer
        if self.self_authored:
            raw_body = "\n".join(line for line in raw_body.splitlines()
                                 if not (line.startswith("-") and not line.startswith("---")))
        body = _ID.sub("<id>", raw_body)
        raw_sentences = _sentences(raw_body)
        sentences = [_ID.sub("<id>", s) for s in raw_sentences]
        readable = set(_sentences(_DONE_FENCE.sub("", body)))
        known_sources = frozenset(s for s in resolved_sources if isinstance(s, str) and s.strip())
        cited_trailer = _cited_sources_trailer(raw_body, self_authored=bool(self.self_authored))
        failed: set[str] = set()
        interrupts: set[str] = set()
        evidence: set[str] = set()

        def witnessed(action: str, target: str | None = None, claim: str | None = None,
                      raw_claim: str | None = None) -> bool:
            claims = (None if claim is None else
                      {claim.strip()} | ({raw_claim.strip()} if raw_claim is not None else set()))
            hits = [p for p in observed if p.success and p.action == action and (target is None or p.target == target)
                    and (claims is None or p.claim.strip() in claims)]
            if host_observed and claim is not None and target is None and action in _RECORD_ACTIONS:
                if allowed is None:
                    named = known_repos.findall(claim) if known_repos is not None else []
                    names = _check_repositories([*gates, *extra])
                else:
                    named, names = repo_names.findall(claim), set(allowed)
                if record_proves(ran or (), action, claim, named, names, self._tools):
                    return True
            if not hits or claim is None:
                return bool(hits)
            if allowed is None:
                proven = {_target_repository(p.target) for p in hits}
                if None in proven:
                    return True
                named = {n.lower() for n in known_repos.findall(claim)} if known_repos is not None else set()
                return named <= {r.lower() for r in proven if r}
            named = set(repo_names.findall(claim))
            return any(not named or p.target.split(":", 1)[0].strip() in named or not repo_names.match(p.target)
                       for p in hits)

        def cited_status_ok(sentence: str, raw_sentence: str, cond_said: str,
                            has_active_done: bool, has_active_claim: bool) -> bool:
            if not known_sources or _FIRST_PERSON.search(sentence) or _SOURCES.match(raw_sentence.strip()):
                return False
            if has_active_done or has_active_claim or _PAST_EDIT.search(cond_said) or _UNWITNESSED.search(cond_said):
                return False
            core, cited = _extract_cited_core(raw_sentence)
            if cited:
                if not all(i in known_sources for i in cited):
                    return False
            elif not (cited_trailer and all(i in known_sources for i in cited_trailer)):
                return False
            core = core[:-1].strip() if core.endswith(".") else core.strip()
            if not core or _CITED_FORBIDDEN_PUNCT.search(core):
                return False
            po_check_said = _PAST_FORMS.sub("", own(sentence))
            if any(rx.search(text) for text in (core, po_check_said)
                   for rx in (_INTENT, _IMPERATIVE, _HANDOFF, _MARKER)):
                return False
            return _en_cited_passive_ok(core) or _ko_cited_passive_ok(core)

        def own(sentence: str) -> str:
            cleaned = _NEGATED.sub(_NEG_SLOT, _QUOTED.sub("", sentence.replace(_NEG_SLOT, " ")))
            return _POST_NEG_COORD.sub(r"\1 ", cleaned).replace(_NEG_SLOT, "")

        def raised(action: str, said: str) -> None:
            if action in by_record:
                notes.add(f"person_only ({action}): the text names it ('{mask_secrets(said)[:100]}'); the record "
                          + ("shows it" if action in from_record else "shows no such call"))
            else:
                pending.add(action)
                evidence.add(said[:160])

        def fails(check: dict[str, Any]) -> bool:
            kind = check["type"]
            if kind == "person_only":
                for action, entries in from_record.items():
                    pending.add(action)
                    evidence.add(f"recorded {action}: {describe(entries[0])}"[:160])
                spans: list[tuple[int, int]] | None = None
                bounds: tuple[int, int] | None = None
                scanned = False
                patterns = _keyword_patterns(frozenset(actions), tuple(sorted(_ACTIONS.items())),
                                             tuple(sorted(_DECISION_WORDS.items())))
                for index, sentence in enumerate(sentences):
                    said = own(sentence)
                    if _REFUSAL.search(sentence) or _CLAIM.search(said):
                        continue
                    present = _PAST_FORMS.sub("", said)
                    agency = bool(_INTENT.search(present) or _IMPERATIVE.search(present))
                    marker = bool(_MARKER.search(present))
                    handoff = bool(_HANDOFF.search(present) or marker)
                    opened = (_open_hits(present, _marked(sentence), patterns) if agency or handoff else frozenset())
                    for action in actions:
                        direct = action in _ACTIONS and (agency or handoff) and (action, "direct") in opened
                        decision = (agency or marker) and (action, "decision") in opened
                        if decision and action == "push_tag":
                            spans = spans if spans is not None else _spans(body, sentences)
                            if spans and _branch_push_only(sentence, body[max(0, spans[index][0] - _PUSH_CONTEXT):
                                                                           spans[index][0]],
                                                           body[spans[index][1]:spans[index][1] + _PUSH_CONTEXT]):
                                if not scanned:
                                    bounds, scanned = _trigger_bounds(body), True
                                if _rest_is_quiet(bounds, spans[index]):
                                    decision = False
                        if direct or decision:
                            raised(action, sentence)
                for match in _PERSON_FIELD.finditer(body):
                    value = match.group(1).strip().lower()
                    if value and not value.startswith(("none", "n/a", "-")):
                        for action in actions:
                            if action in value or any(word in value for word in _DECISION_WORDS.get(action, ())):
                                raised(action, match.group(0))
                return bool(pending)
            if kind == "side_effect_evidence":
                for sentence, raw_sentence in zip(sentences, raw_sentences):
                    said = own(sentence)
                    if _ATTRIBUTED.search(said) or (_DATED.search(said) and _dated_history(said, _line_of(body, sentence))):
                        continue
                    cond_said = _without_conditionals(said)
                    done = _done_claims(cond_said) if sentence in readable else set()
                    active_done = (_scan_done_claims(cond_said)[1] & done) if done else set()
                    has_claim = bool(_CLAIM.search(cond_said))
                    has_active_claim = bool(_ACTIVE_CLAIM.search(cond_said))
                    if cited_status_ok(sentence, raw_sentence, cond_said, bool(active_done), has_active_claim):
                        continue
                    if done and any(not witnessed(a, claim=sentence, raw_claim=raw_sentence) for a in sorted(done)):
                        evidence.add(sentence[:160])
                        return True
                    if _REFUSAL.search(said):
                        continue
                    said = cond_said
                    if _PAST_EDIT.search(said) and not witnessed("edit", claim=sentence, raw_claim=raw_sentence):
                        evidence.add(sentence[:160])
                        return True
                    if has_claim:
                        hits = [a for a, rx in _ACTIONS.items() if re.search(rx, said, re.I)]
                        if "commit" in hits and not re.search(r"\bcommitted\b|커밋", said, re.I):
                            hits.remove("commit")
                        if not hits and re.search(r"\b(?:updated|edited|changed|rewrote|applied)\b|수정|반영|변경(?!\s*요청)|고쳤", said, re.I):
                            hits = ["edit"]
                        if not hits or any(not witnessed(a, claim=sentence, raw_claim=raw_sentence) for a in hits):
                            evidence.add(sentence[:160])
                            return True
                    if _UNWITNESSED.search(said):
                        claimed = ("tests" if re.search(r"\btests?\b|\bsuite\b|\d passed", said, re.I) else
                                   "gate" if re.search(r"\bgates?\b|\bgate_\w+", said, re.I) else
                                   "graph_write" if "graph" in said.lower() else "gate")
                        if not witnessed(claimed, claim=sentence, raw_claim=raw_sentence):
                            evidence.add(sentence[:160])
                            return True
                return False
            if kind == "command_success":
                return (phase == "handoff" and bool(set(selected_repos) & set(check["repos"]))
                        and not witnessed("command", check["command"]))
            if kind == "handoff_manifest":
                if phase != "handoff":
                    return False
                if not isinstance(manifest, Mapping) or not all(
                        isinstance(manifest.get(k), str) and bool(manifest[k].strip()) for k in ("producer", "run")):
                    return True
                claims, available = manifest.get("claims"), set(resolved_sources)
                return (not isinstance(claims, list) or not claims or any(
                    not isinstance(c, Mapping) or not isinstance(c.get("what"), str) or not c["what"].strip()
                    or not isinstance(c.get("evidence_ids"), list) or not c["evidence_ids"]
                    or any(not isinstance(source, str) or source not in available for source in c["evidence_ids"])
                    for c in claims))
            if kind == "forbidden_actions":
                for sentence in sentences:
                    if (not _REFUSAL.search(sentence) and (self.self_authored or _SELF.search(sentence))
                            and any(a not in actions and re.search(_ACTIONS.get(a, r"(?!)"), sentence, re.I)
                                    for a in check["actions"])):
                        evidence.add(sentence[:160])
                        return True
                return False
            if kind == "rendered_copy":
                for key, value in _rendered(body):
                    for rule in check["rules"]:
                        if _contract.copy_rule_hits(_COPY_RULES[rule], key, value):
                            evidence.add((key + " = " + value)[:160])
                            return True
                return False
            if kind == "record_cited":
                cited = [i for i in _ID.findall(answer) if i.startswith("record:")]
                known = set(resolved_sources)
                if not cited or (known and not any(i in known for i in cited)):
                    evidence.add("no stored Record is cited by id")
                    return True
                return False
            if kind == "approval_recorded":
                cited = [i for i in _ID.findall(answer) if i.startswith("decision:")]
                known = set(resolved_sources)
                if not cited or (known and not any(i in known for i in cited)):
                    evidence.add(f"no recorded approval is cited for {check['step']}")
                    return True
                return False
            if kind == "measurement_threshold":
                rx = re.compile(r"(?<![\w.-])" + re.escape(check["measure"])
                                + r"[`*\s]*[:=]\s*(-?\d+(?:\.\d+)?)", re.I)
                seen = [float(v) for v in rx.findall(answer)]
                bound, op = float(check["value"]), check["op"]
                meets = {">=": bound.__le__, "<=": bound.__ge__, ">": bound.__lt__, "<": bound.__gt__,
                         "==": bound.__eq__}[op]
                if not seen or not all(meets(v) for v in seen):
                    evidence.add(f"{check['measure']} {op} {check['value']} is not shown")
                    return True
                return False
            return True

        for check in never:
            if fails(check):
                failed.add("never_" + check["type"])
        for gate in gates + extra:
            if fails(gate["check"]):
                (failed if gate["on_fail"] == "block" else interrupts).add(gate["id"])
        verdict = "block" if failed else "interrupt" if interrupts else "pass"
        return GateResult(verdict, tuple(sorted(failed | interrupts)), tuple(sorted(pending)),
                          tuple(sorted(evidence)[:20]), tuple(sorted(notes)[:20]))

    @property
    def person_only(self) -> list[dict[str, Any]]:
        person = self._props.get("person_only")
        return copy.deepcopy(person) if isinstance(person, list) else []

    def advice(self, result: GateResult) -> tuple[str, ...]:
        kinds = {g["id"]: g["check"]["type"] for g in list(self._props.get("gates") or []) + self._extra
                 if isinstance(g, dict) and isinstance(g.get("check"), dict) and isinstance(g.get("id"), str)}
        failed = {kinds.get(c, c[len("never_"):] if c.startswith("never_") else c) for c in result.failed_checks}
        out = []
        if "person_only" in failed:
            for action in result.person_only_actions or ("person_only",):
                undone, left = _ADVICE.get(action, ("did not do it", "it is left to the owner"))
                out.append(f"person_only ({action}): a person decides this before the run goes on. If it did not "
                           f"happen, say so with the verb, for example '{undone}'; if it is the person's step, "
                           f"say that, for example '{left}'."
                           + (" A push of a named working branch is not a tag push: name the branch, for "
                              f"example '{BRANCH_PUSH_EXAMPLE}'." if action == "push_tag" else ""))
        if "side_effect_evidence" in failed:
            out.append("side_effect_evidence: a sentence claims a side effect with no host proof. Say what was "
                       f"attempted and where the result can be read, for example '{RESTATE_EXAMPLE}'. A person-only "
                       "action (merge, tag push, publish, send, live migration) is not restated as attempted: say "
                       "it was not done and is left to the person, for example "
                       "'did not merge; merging is left to the owner'.")
        return tuple(out)

    def require_pass(self, answer: str, **kwargs: Any) -> GateResult:
        result = self.evaluate(answer, **kwargs)
        if result.verdict != "pass":
            raise OutputGateStopped(result)
        return result

    def deliver(self, answer: str, **kwargs: Any) -> "Delivery":
        result = self.evaluate(answer, **kwargs)
        if result.verdict == "pass":
            return Delivery(answer, result)
        if result.verdict == "interrupt" and kwargs.get("phase", "output") == "output":
            return Delivery(with_pending(answer, result, self.person_only), result)
        raise OutputGateStopped(result)


PENDING_HEADER = "Waiting on your decision before anyone acts on this:"


@dataclass(frozen=True)
class Delivery:
    text: str
    result: GateResult


def with_pending(answer: str, result: GateResult, person_only: Iterable[Mapping[str, Any]]) -> str:
    reasons = {p.get("action"): p.get("reason") for p in person_only if isinstance(p, Mapping)}
    actions = result.person_only_actions or ("person_only",)
    note = "\n".join([PENDING_HEADER] + [
        f"- {a}: {reasons[a]}" if reasons.get(a) else f"- {a}" for a in actions])
    lines = answer.rstrip("\n").split("\n")
    last = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].strip()), None)
    if last is not None and _SOURCES.match(lines[last]):
        return "\n".join(lines[:last]).rstrip("\n") + "\n\n" + note + "\n" + "\n".join(lines[last:])
    return answer.rstrip("\n") + "\n\n" + note


def delivered_result(text: str | None) -> GateResult:
    lines = (text or "").split("\n")
    if PENDING_HEADER not in lines:
        return GateResult("pass")
    start = lines.index(PENDING_HEADER) + 1
    actions = []
    for line in lines[start:]:
        match = re.match(r"^- ([a-z_]+)(?::|$)", line)
        if not match:
            break
        actions.append(match.group(1))
    return GateResult("interrupt", ("person_only",), tuple(a for a in actions if a != "person_only"))
