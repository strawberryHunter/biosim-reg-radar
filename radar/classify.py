"""Rule-based tagging and scoring.

Rules are kept deliberately simple and readable so RA staff can audit
why an item was ranked the way it was. An LLM summary step can be added
on top (see radar/summarize.py), but ranking never depends on it.
"""
from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path

from .models import Announcement

# 위에서부터 먼저 맞는 규칙이 이긴다. 한글·영문·일본어 패턴을 같은 줄에 둔다.
# 같은 유형이 여러 줄에 나올 수 있다 (좁은 예외 규칙을 앞에 두기 위해).
TOPIC_RULES: list[tuple[str, str]] = [
    # 초안 문서가 맨 앞: 주제와 무관하게 조치가 "기한 내 의견 제출" 이다 (예: 교체투여 연구 초안).
    # MFDS 는 초안을 행정예고·입법예고·고시안 형태로 낸다.
    ("guidance_draft", r"draft (guidance|reflection|guideline)|guid(ance|eline)\b.*\bdraft\b"
                       r"|comments open|consultation on .*guid"
                       r"|concept paper|request for comments?"
                       r"|개정안|제정안|고시안|개정령안|의견조회|행정예고|입법예고"
                       # 일본어: "案" 단독은 "案内"(안내)에도 걸려서 괄호 안의 案·改正案 등으로만 잡는다.
                       r"|[（(]案[）)]|改正案|制定案|案に(関する|つい)|意見の?募集|パブリックコメント"),
    # 일본어 "切替" 는 시스템 전환 공지에도 쓰여서 바이오시밀러 표현과 함께 나올 때만 잡는다.
    ("interchangeability", r"interchangeab|switching stud|상호교체|互換性"
                           r"|(バイオ後続品|バイオシミラー).*切り?替|切り?替.*(バイオ後続品|バイオシミラー)"),
    # 최종 가이던스를 safety 보다 위로 올림: 제목에 safety·labeling 이 들어간 가이던스 문서가
    # PV 로 가지 않고 RA/QA 의 갭 평가로 가도록. "안내서 개정" 단독은 행정 안내라 제외하고 "민원인 안내서" 만 잡는다.
    ("guidance_final", r"final guidance|guidance for industry|revised guideline|guideline.*(final|revised|adopted)"
                       r"|최종 개정|가이드라인 .*공고|가이드라인\s*(제정|개정)(?!안)|민원인\s*안내서|일부개정고시(?!안)"
                       r"|(指針|ガイドライン|ガイダンス).*(改正|制定|発出|公表)|質疑応答集|通知の(一部)?改正|手引き"),
    # 적응증 추가 승인은 라벨 변경을 동반하지만 조치는 허가 쪽이라 safety 보다 앞에 둔다.
    ("approval", r"approv\w*.*\bindication\b|効能(・効果)?追加"),
    # GMP 인증서 회수는 제품 회수(recall)가 아니라 실사 결과다.
    ("inspection", r"\bgmp certificat"),
    ("safety", r"safety|\brecall|labell?ing|boxed warning|new warnings?\b|\bprac\b|\bdhpc\b"
               r"|dear health ?care professional|\brems\b"
               r"|허가사항 변경|사용상의\s*주의사항|판매\s*중지|사용\s*중지|안전성|회수"
               # 일본어 "回収"·"安全性" 단독은 수거함·세미나 공지에도 걸려서 제품 회수·안전성 정보 표현으로 좁힌다.
               r"|使用上の注意|添付文書.*改訂|自主回収|回収命令|製品回収|出荷停止"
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
    out += [f"[cutover] {k} 는 숫자여야 합니다" for k, v in wl.get("cutover", {}).items() if not _is_num(v)]
    return out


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


def classify(a: Announcement, wl: dict) -> Announcement:
    text = f"{a.title} {a.summary}"
    a.topic = detect_topic(a.title) if detect_topic(a.title) != "other" else detect_topic(text)
    mol_cfg = wl["molecules"]
    a.molecules = detect_molecules(a.title, mol_cfg["portfolio"], mol_cfg.get("aliases"))
    a.biosimilar = bool(BIOSIMILAR_RE.search(text))

    t_weight, owner, action = wl["topics"].get(a.topic, wl["topics"]["other"])
    r_weight = wl["regions"]["weights"].get(a.region, 1)
    score = t_weight + r_weight
    if a.molecules:
        score += 3
    if a.biosimilar:
        score += 2
    a.score = score
    th = wl["thresholds"]
    a.priority = "high" if score >= th["high"] else "medium" if score >= th["medium"] else "low"
    a.owner, a.action = owner, action
    return a
