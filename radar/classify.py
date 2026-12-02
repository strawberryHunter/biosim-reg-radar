"""Rule-based tagging and scoring.

Rules are kept deliberately simple and readable so RA staff can audit
why an item was ranked the way it was. An LLM summary step can be added
on top (see radar/summarize.py), but ranking never depends on it.
"""
from __future__ import annotations

import os
import re
import tomllib
from datetime import date
from pathlib import Path

from .digest import SLACK_BLOCK_LIMIT
from .models import Announcement

# 위에서부터 먼저 맞는 규칙이 이긴다. 한글·영문·일본어 패턴을 같은 줄에 둔다.
# 같은 유형이 여러 줄에 나올 수 있다 (좁은 예외 규칙을 앞에 두기 위해).
TOPIC_RULES: list[tuple[str, str]] = [
    # 초안 문서가 맨 앞: 주제와 무관하게 조치가 "기한 내 의견 제출" 이다 (예: 교체투여 연구 초안).
    # MFDS 는 초안을 행정예고·입법예고·고시안 형태로 낸다.
    ("guidance_draft", r"draft (guidance|reflection|guideline)|guid(ance|eline)\b.*\bdraft\b"
                       r"|comments open|consultation on .*guid"
                       r"|concept paper|request for (information|comments?)"
                       r"|개정안|제정안|고시안|개정령안|의견조회|행정예고|입법예고"
                       # 일본어: "案" 단독은 "案内"(안내)에도 걸려서 괄호 안의 案·改正案 등으로만 잡는다.
                       r"|[（(]案[）)]|改正案|制定案|案に(関する|つい)|意見の?募集|パブリックコメント"),
    # 일본어 "切替" 는 시스템 전환 공지에도 쓰여서 바이오시밀러 표현과 함께 나올 때만 잡는다.
    ("interchangeability", r"interchangeab|switching stud|상호교체|互換性"
                           r"|(バイオ後続品|バイオシミラー).*切り?替|切り?替.*(バイオ後続品|バイオシミラー)"),
    # 최종 가이던스를 safety 보다 위로 올림: 제목에 safety·labeling 이 들어간 가이던스 문서가
    # PV 로 가지 않고 RA/QA 의 갭 평가로 가도록. "안내서 개정" 단독은 행정 안내라 제외하고 "민원인 안내서" 만 잡는다.
    # 상태 단어 없이 문서 이름만 있는 제목("Guideline on …", "Guidance on …", "Reflection paper …")도 가이던스다.
    # 초안은 위 규칙이 먼저 잡는다. 대체된 옛 판("(superseded)")은 새 문서가 아니라 잡지 않는다.
    # 식약처 보도자료는 "가이드라인 2종 제정" · "가이드라인 마련" · "가이드라인 발간" 처럼 쓴다.
    ("guidance_final", r"final guidance|guidance for industry|revised guideline|guideline.*(final|revised|adopted)"
                       r"|\b(guideline|guidance) on\b(?!.*superseded)|reflection paper(?!.*superseded)"
                       r"|최종 개정|가이드라인 .*공고|가이드라인\s*(\d+\s*종\s*)?(제정|개정|마련|발간|제공|배포)(?!안)|민원인\s*안내서|일부개정고시(?!안)"
                       r"|(指針|ガイドライン|ガイダンス).*(改正|制定|発出|公表)|質疑応答集|通知の(一部)?改正|手引き"),
    # 적응증 추가 승인은 라벨 변경을 동반하지만 조치는 허가 쪽이라 safety 보다 앞에 둔다.
    ("approval", r"approv\w*.*\bindication\b|効能(・効果)?追加"),
    # GMP 인증서 회수는 제품 회수(recall)가 아니라 실사 결과다.
    ("inspection", r"\bgmp certificat"),
    # 제품 회수(품질 결함)는 안전성(표시 변경 · 안전성 정보)과 할 일이 다르다: PV 의 표시 검토가 아니라 QA 의 원료 · 제조소 확인이다.
    # safety 보다 앞에 둔다 ("Issues Recall and Consumer Safety Alert" 는 회수). 캐나다 회수 피드는 제목에 "recall" 없이
    # "Affected lot may contain foreign matter" · "Out of Specification" 처럼 사유만 쓴다.
    # 일본어 "回収" 단독은 수거함 공지에도 걸려서 제품 회수 표현으로 좁힌다.
    ("recall", r"\brecall|affected lots?|foreign matter|out of specification"
               r"|회수"
               r"|自主回収|回収命令|製品回収"),
    ("safety", r"safety|labell?ing|boxed warning|new warnings?\b|\bprac\b|\bdhpc\b"
               r"|dear health ?care professional|\brems\b"
               r"|허가사항 변경|사용상의\s*주의사항|판매\s*중지|사용\s*중지|안전성|안전사용"
               # 일본어 "安全性" 단독은 세미나 공지에도 걸려서 안전성 정보 표현으로 좁힌다.
               r"|使用上の注意|添付文書.*改訂|出荷停止"
               r"|安全性(速報|情報)|安全性に関する(お知らせ|情報)|ブルーレター|イエローレター"),
    # 임상시험 승인·수수료 공지는 "approved" 가 들어가도 제품 허가가 아니다. approval 보다 앞에 둔다.
    ("other", r"\bIND\b|임상시험계획|fee schedule|수수료|治験|手数料"),
    ("approval", r"authori[sz]ation granted|approved|approval|positive opinion|negative opinion"
                 r"|complete response letter|withdrawal of (the )?(marketing authori[sz]ation )?application|refus(al|ed)"
                 r"|품목허가|허가\s*(승인|취소)|(바이오시밀러|동등생물의약품)\s*허가"
                 # 일본 승인 전 단계: 약사심의회 부회 심의 (EU 의 CHMP opinion 에 해당)
                 # "承認申請"·"承認審査" 는 절차 안내라 허가 결과가 아니다.
                 r"|承認(?!申請|審査)|部会.*審議|申請の?取り?下げ"),
    ("inspection", r"inspection|warning letter|\bgmp (non-?complian|certificat)|form 483"
                   r"|실태조사|행정처분|업무정지"
                   r"|適合性調査|査察|実地調査|業務停止|行政処分|改善命令"),
    # listing 단독은 "제품 등록(listing) 요건" 같은 행정 공지에도 걸려서 뺐다. 약가 등재는 reimburse·PBS 로 잡는다.
    ("pricing", r"reimburse|\bpric(e|es|ing)\b|\bpbac\b|\bpbs\b|health technology assessment|\bhta\b"
                r"|약가|요양급여|급여\s*등재|상한금액"
                r"|薬価|保険適用|費用対効果評価"),
    ("consultation", r"consultation|의견 수렴"),
]
# 바이오시밀러를 가리키는 표현. 일본 명명 관례: "アダリムマブ後続1", "ウステキヌマブBS".
# "後続" 단독이나 "BS" 단독은 넓어서 숫자·가타카나와 붙어 있을 때만 잡는다.
BIOSIMILAR_RE = re.compile(
    r"biosimilar|follow-on biologic|biocomparable|similar biological medicinal product|subsequent entry biologic"
    r"|바이오시밀러|동등생물의약품"
    r"|バイオ後続品|バイオシミラー|後続\s*[0-9０-９]|(?<=[ァ-ヶー])BS",
    re.I)
# 점수 가산점. 홈페이지 상세 서랍의 "점수 근거" 도 이 값으로 계산한다 (radar/site.py).
MOLECULE_BONUS = 3
BIOSIMILAR_BONUS = 2

# 본문 날짜 찾기. 패턴 문자열은 홈페이지의 "소식 추가" 분류(자바스크립트)도 그대로 쓴다 (rules_for_page).
# 그룹: 1-3 = 2026.12.7 / 2026-12-07 / 2026년 12월 7일, 4-6 = Dec 7, 2026, 7-9 = 7 December 2026
DATE_PATTERN = (r"(20\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})(?:\s*일|\.)?"
                r"|(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2}),?\s+(20\d{2})"
                r"|(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+(20\d{2})")
# 날짜 바로 뒤가 "부터 시행" 이면 시행일. 아니면 같은 줄의 날짜 앞 60자 안 단어로 정한다 (둘 다 있으면 날짜에 더 가까운 쪽).
COMMENT_PATTERN = r"comment|의견|consultation|パブリックコメント|意見"
# "시행규칙"·"시행령"·"시행세칙"(법령 이름)은 시행일을 뜻하지 않는다
EFFECTIVE_PATTERN = r"effective|takes? effect|comes? into (force|effect)|apply from|시행(?!규칙|령|세칙)|施行(?!規則|令)|適用"
EFFECTIVE_AFTER_PATTERN = r"^\s*(부터)?\s*(시행(?!규칙|령|세칙)|施行(?!規則|令)|適用)"
DATE_WINDOW = 60
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DATE_RE = re.compile(DATE_PATTERN, re.I)
_COMMENT_RE = re.compile(COMMENT_PATTERN, re.I)
_EFFECTIVE_RE = re.compile(EFFECTIVE_PATTERN, re.I)
_EFFECTIVE_AFTER_RE = re.compile(EFFECTIVE_AFTER_PATTERN, re.I)


def default_watchlist() -> Path:
    """기본 watchlist 경로. 환경변수 RADAR_WATCHLIST 가 있으면 그 파일 (테스트는 고정된 기준 설정을 쓴다)."""
    return Path(os.getenv("RADAR_WATCHLIST") or Path(__file__).resolve().parents[1] / "config" / "watchlist.toml")


def load_watchlist(path: str | Path) -> dict:
    """watchlist.toml 을 읽고 검사한다. 팀이 손으로 고치는 파일이라 틀린 곳을 줄 번호·항목으로 알려 준다."""
    with open(path, "rb") as f:
        try:
            wl = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise ValueError(f"{path}: 형식 오류 — {e}. 따옴표·대괄호·'=' 뒤 값을 확인하세요") from e
    problems = watchlist_problems(wl)
    if problems:
        raise ValueError(f"{path}: 설정 확인 필요\n" + "\n".join(f"  - {p}" for p in problems))
    return wl


def _is_num(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _topic_problems(topics: object) -> list[str]:
    """[topics] 에 분류 규칙이 쓰는 유형이 모두 있고, 각 값이 [가중치, 담당, 조치] 인지."""
    if not isinstance(topics, dict):
        return ["[topics] 절이 없습니다"]
    needed = dict.fromkeys([t for t, _ in TOPIC_RULES] + ["other"])
    out = [f"[topics] 에 '{t}' 가 없습니다 (분류 규칙이 쓰는 유형)" for t in needed if t not in topics]
    for name, v in topics.items():
        if not (isinstance(v, list) and len(v) == 3 and _is_num(v[0]) and all(isinstance(x, str) for x in v[1:])):
            out.append(f"[topics] {name} = [가중치(숫자), \"담당\", \"조치\"] 형식이어야 합니다")
    return out


def _subject_problems(subjects: object) -> list[str]:
    """[subjects] 는 주제 이름 → 단어(정규식) 목록. 정규식이 틀리면 어느 주제의 어느 단어인지 알려 준다."""
    if not isinstance(subjects, dict):
        return ["[subjects] 는 \"주제\" = [\"단어\", ...] 형식이어야 합니다"]
    out = []
    for name, pats in subjects.items():
        if not (isinstance(pats, list) and all(isinstance(p, str) for p in pats)):
            out.append(f"[subjects] {name} = [\"단어\", ...] 목록이어야 합니다")
            continue
        for pat in pats:
            try:
                re.compile(pat)
            except re.error as e:
                out.append(f"[subjects] {name} 의 '{pat}' 는 정규식 오류입니다 ({e})")
    return out


def _scope_problems(scope: object) -> list[str]:
    """[scope] exclude_title · exclude_section 은 정규식 목록, exclude_url 은 주소 조각 목록."""
    if not isinstance(scope, dict):
        return ["[scope] 는 exclude_title = [...], exclude_url = [...] 형식이어야 합니다"]
    out = [f"[scope] {k} = [\"...\", ...] 목록이어야 합니다" for k in ("exclude_title", "exclude_url", "exclude_section")
           if not (isinstance(scope.get(k, []), list) and all(isinstance(x, str) for x in scope.get(k, [])))]
    for key in ("exclude_title", "exclude_section") if not out else ():
        for pat in scope.get(key, []):
            try:
                re.compile(pat)
            except re.error as e:
                out.append(f"[scope] {key} 의 '{pat}' 는 정규식 오류입니다 ({e})")
    return out


def watchlist_problems(wl: dict) -> list[str]:
    """설정 값의 형식 문제를 모두 모아 돌려준다. 문제가 없으면 빈 목록."""
    out: list[str] = []
    portfolio = wl.get("molecules", {}).get("portfolio")
    if not (isinstance(portfolio, list) and all(isinstance(m, str) for m in portfolio)):
        out.append('[molecules] portfolio = ["성분", ...] 목록이 필요합니다')
    weights = wl.get("regions", {}).get("weights")
    if not (isinstance(weights, dict) and all(_is_num(v) for v in weights.values())):
        out.append("[regions] weights = { US = 3, ... } 처럼 숫자여야 합니다")
    out += _topic_problems(wl.get("topics"))
    th = wl.get("thresholds", {})
    if not (_is_num(th.get("high")) and _is_num(th.get("medium"))):
        out.append("[thresholds] high, medium 은 따옴표 없는 숫자여야 합니다 (예: high = 9)")
    elif th["high"] < th["medium"]:
        out.append("[thresholds] high 가 medium 보다 작습니다")
    for sec, key in (("digest", "low_items_max"), ("dedupe", "retention_days")):
        if key in wl.get(sec, {}) and not _is_num(wl[sec][key]):
            out.append(f"[{sec}] {key} 는 숫자여야 합니다")
    slack_max = wl.get("slack", {}).get("max_items", 1)
    if not (_is_num(slack_max) and 1 <= slack_max <= SLACK_BLOCK_LIMIT - 2):
        out.append(f"[slack] max_items 는 1~{SLACK_BLOCK_LIMIT - 2} 사이 숫자여야 합니다 (Slack 한 메시지는 {SLACK_BLOCK_LIMIT}블록까지)")
    out += [f"[cutover] {k} 는 숫자여야 합니다" for k, v in wl.get("cutover", {}).items() if not _is_num(v)]
    out += _subject_problems(wl.get("subjects", {}))
    out += [f"[agencies] {k} = [\"지역\", \"표시 이름\", \"사이트 주소\", ...] 형식이어야 합니다" for k, v in wl.get("agencies", {}).items()
            if not (isinstance(v, list) and len(v) >= 2 and all(isinstance(x, str) for x in v))]
    names = wl.get("agency_names", {})
    if not isinstance(names, dict):
        out.append('[agency_names] 는 기관 = ["이름", ...] 표여야 합니다')
    else:
        out += [f'[agency_names] {k} = ["이름", ...] 형식이어야 하고 [agencies] 에 있는 기관이어야 합니다' for k, v in names.items()
                if not (isinstance(v, list) and v and all(isinstance(x, str) and x.strip() for x in v) and k in wl.get("agencies", {}))]
    out += [f"[deadlines] {k} 는 숫자여야 합니다" for k, v in wl.get("deadlines", {}).items() if not _is_num(v)]
    arch = wl.get("archive", {})
    if not isinstance(arch, dict) or not _is_num(arch.get("after_days", 0)) or arch.get("after_days", 0) < 0:
        out.append("[archive] after_days 는 0 이상의 숫자여야 합니다 (0 = 보관으로 내리지 않음)")
    out += _scope_problems(wl.get("scope", {}))
    out += [f"[checklists] {k} = [\"부서: 할 일\", ...] 목록이어야 합니다" for k, v in wl.get("checklists", {}).items()
            if not (isinstance(v, list) and all(isinstance(x, str) for x in v))]
    return out


TOPIC_IDS = tuple(dict.fromkeys([t for t, _ in TOPIC_RULES] + ["other"]))   # 쓸 수 있는 유형 id (sources.toml default_topic 검사용)


def detect_topic(text: str) -> str:
    for topic, pat in TOPIC_RULES:
        if re.search(pat, text, re.I):
            return topic
    return "other"


def detect_molecules(text: str, portfolio: list[str], aliases: dict[str, list[str]] | None = None) -> list[str]:
    """제목에 포트폴리오 성분(영문 INN 또는 watchlist 의 별칭)이 있으면 영문 INN 으로 돌려준다."""
    aliases = aliases or {}
    low = text.lower()
    return [m for m in portfolio
            if any(name.lower() in low for name in [m, *aliases.get(m, [])])]


def detect_subjects(text: str, subjects: dict[str, list[str]]) -> list[str]:
    """watchlist [subjects] 의 주제 묶음 중 단어(정규식)가 하나라도 맞는 것. 순서는 설정 파일 순서."""
    return [name for name, pats in subjects.items() if any(re.search(p, text, re.I) for p in pats)]


def out_of_scope(title: str, url: str, scope: dict, section: str = "") -> bool:
    """watchlist [scope]: 제목의 단어(정규식)나 주소 조각, 피드의 분류 칸(정규식)이 맞으면 의약품이 아닌 공지(식품·화장품·의료기기 구역 등)."""
    return (any(re.search(p, title, re.I) for p in scope.get("exclude_title", []))
            or any(part in url for part in scope.get("exclude_url", []))
            or (bool(section) and any(re.search(p, section, re.I) for p in scope.get("exclude_section", []))))


def _iso(m: re.Match) -> str:
    """날짜 패턴 맞은 것 → YYYY-MM-DD. 없는 날짜(2월 30일 등)는 ""."""
    g = m.groups()
    if g[0]:
        y, mo, d = int(g[0]), int(g[1]), int(g[2])
    elif g[3]:
        y, mo, d = int(g[5]), _MONTHS.index(g[3].lower()) + 1, int(g[4])
    else:
        y, mo, d = int(g[8]), _MONTHS.index(g[7].lower()) + 1, int(g[6])
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return ""


def _last_at(rx: re.Pattern, s: str) -> int:
    """s 안에서 마지막으로 맞은 위치. 없으면 -1."""
    hits = [m.start() for m in rx.finditer(s)]
    return hits[-1] if hits else -1


def extract_dates(text: str) -> tuple[str, str]:
    """본문에서 (의견 제출 마감일, 시행일). 마감은 가장 늦은 날짜(기간의 끝), 시행은 가장 이른 날짜. 없으면 ""."""
    comment: list[str] = []
    effective: list[str] = []
    for m in _DATE_RE.finditer(text):
        iso = _iso(m)
        if not iso:
            continue
        if _EFFECTIVE_AFTER_RE.match(text[m.end():m.end() + 12]):      # "2027년 1월 1일부터 시행" — 앞줄의 "의견" 보다 확실하다
            effective.append(iso)
            continue
        before = text[max(0, m.start() - DATE_WINDOW):m.start()].rsplit("\n", 1)[-1]   # 같은 줄 안에서만 본다
        c, e = _last_at(_COMMENT_RE, before), _last_at(_EFFECTIVE_RE, before)
        if c >= 0 and c >= e:
            comment.append(iso)
        elif e >= 0:
            effective.append(iso)
    return (max(comment) if comment else "", min(effective) if effective else "")


def rules_for_page(wl: dict) -> dict:
    """홈페이지의 "소식 추가" 가 수집된 공지와 같은 규칙으로 분류하도록 넘기는 값 (패턴 문자열·가중치·체크리스트)."""
    mol = wl["molecules"]
    return {"topic_rules": [list(r) for r in TOPIC_RULES], "biosimilar": BIOSIMILAR_RE.pattern,
            "subjects": wl.get("subjects", {}), "checklists": wl.get("checklists", {}),
            "agencies": wl.get("agencies", {}), "agency_names": wl.get("agency_names", {}), "deadlines": wl.get("deadlines", {}), "archive": wl.get("archive", {}), "scope": wl.get("scope", {}),
            "dates": {"date": DATE_PATTERN, "comment": COMMENT_PATTERN, "effective": EFFECTIVE_PATTERN,
                      "effective_after": EFFECTIVE_AFTER_PATTERN, "window": DATE_WINDOW},
            "topics": wl["topics"], "regions": wl["regions"]["weights"], "thresholds": wl["thresholds"],
            "molecules": mol["portfolio"], "aliases": mol.get("aliases", {}),
            "bonus": {"molecule": MOLECULE_BONUS, "biosimilar": BIOSIMILAR_BONUS}}


def rate(a: Announcement, wl: dict) -> Announcement:
    """정해진 유형·시장·성분·바이오시밀러 언급으로 점수·등급·담당·권장 조치를 채운다."""
    t_weight, owner, action = wl["topics"].get(a.topic, wl["topics"]["other"])
    r_weight = wl["regions"]["weights"].get(a.region, 1)
    score = t_weight + r_weight
    if a.molecules:
        score += MOLECULE_BONUS
    if a.biosimilar:
        score += BIOSIMILAR_BONUS
    a.score = score
    th = wl["thresholds"]
    a.priority = "high" if score >= th["high"] else "medium" if score >= th["medium"] else "low"
    a.owner, a.action = owner, action
    return a


def classify(a: Announcement, wl: dict) -> Announcement:
    text = f"{a.title} {a.summary}"
    a.topic = detect_topic(a.title)
    if a.topic == "other":
        # 제목에 유형 단어가 없으면 피드 · 문서 종류의 기본 유형이 먼저, 본문은 기본 유형이 없을 때만 읽는다.
        # 본문의 단어는 문서 성격이 아닐 때가 많다 (규칙 초록의 "safety", 자격 박탈 명령 초록의 "approved").
        # 기본 유형이 "other" 면 본문을 읽지 않고 기타로 둔다.
        a.topic = a.default_topic or detect_topic(text)
    elif a.topic == "guidance_final" and a.default_topic == "guidance_draft":
        a.topic = "guidance_draft"  # 초안만 싣는 피드(의견수렴 목록 · 규칙안): 제목에 "draft" 가 없어 최종으로 읽혀도 초안이다
    mol_cfg = wl["molecules"]
    a.molecules = detect_molecules(a.title, mol_cfg["portfolio"], mol_cfg.get("aliases"))
    a.biosimilar = bool(BIOSIMILAR_RE.search(text))
    scoped = not a.molecules and not a.biosimilar and out_of_scope(a.title, a.url, wl.get("scope", {}), a.section)
    if scoped:
        a.topic = "other"   # 범위 밖 공지는 유형을 기타로 내린다 (숨기지 않음). 우리 성분·바이오시밀러 언급이 있으면 그대로 둔다

    rate(a, wl)
    a.subjects = [] if scoped else detect_subjects(text, wl.get("subjects", {}))   # 범위 밖 공지는 주제 묶음에 넣지 않는다 (식품 회수가 "라벨링·허가변경" 에 섞이지 않게)
    a.comment_due, a.effective = extract_dates(text)
    return a
