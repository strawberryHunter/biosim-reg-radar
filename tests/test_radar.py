import json
from pathlib import Path

import pytest

from radar.classify import classify, detect_molecules, detect_topic, load_watchlist, rate
from radar.cli import run
from radar.dedupe import SeenStore
from radar.models import Announcement
from radar.sources import FixtureSource

ROOT = Path(__file__).resolve().parents[1]
FEEDS = ROOT / "data/synthetic/feeds"
WL = load_watchlist(ROOT / "tests/fixtures/watchlist.toml")


def ann(title, region="US", summary=""):
    return Announcement(id=title, agency="FDA", region=region, published="2026-11-24",
                        title=title, summary=summary, url="https://example.org")


@pytest.mark.parametrize("title,topic", [
    ("Interchangeable designation granted for adalimumab biosimilar SYN-1", "interchangeability"),
    ("Recall notice: SYN-2 prefilled syringe lot", "recall"),
    # 회수는 안전성보다 먼저 (규칙 순서). 캐나다 회수 피드는 "recall" 없이 사유만 쓴다
    ("SYN Holdings, LLC Issues Recall and Consumer Safety Alert", "recall"),
    ("SYN Senna: Affected lot may contain foreign matter (silica-based)", "recall"),
    ("SYN Collagen Lemon Lime: The affected lots may contain foreign matter", "recall"),
    ("Various SYN Transdermal Patch and System: Out of Specification (Assay and Impurity)", "recall"),
    ("SYN-9 주사제 회수 · 폐기 명령", "recall"),
    ("인플릭시맙 제제 판매중지 및 회수 조치", "recall"),
    # 회수 가이던스 · GMP 인증서 회수 · 안전성 정보는 회수 유형이 아니다
    ("Product Recalls, Including Removals and Corrections; Guidance for Industry", "guidance_final"),
    ("GMP certificate withdrawn after recall of SYN batches", "inspection"),
    ("Health agency warns of rare but serious risk of vision loss with SYN drugs", "other"),
    ("Safety communication: updated labeling for SYN products", "safety"),
    ("Draft guidance: comparative efficacy studies - comments open", "guidance_draft"),
    ("Final guidance: quality considerations for demonstrating biosimilarity", "guidance_final"),
    ("Marketing authorisation granted for rituximab biosimilar SYN-3", "approval"),
    ("Warning letter issued to drug substance manufacturer", "inspection"),
    ("바이오시밀러 약가 산정 결과 고시", "pricing"),
    ("민원 처리 안내서 개정 안내", "other"),
    # 초안: MFDS 행정예고·입법예고, 영문 concept paper·의견 요청
    ("동등생물의약품 평가 가이드라인 개정 행정예고", "guidance_draft"),
    ("의약품 품목허가·신고·심사 규정 일부개정고시안 행정예고", "guidance_draft"),
    ("약사법 시행규칙 일부개정령안 입법예고", "guidance_draft"),
    ("Concept paper on the revision of the biosimilar quality guideline", "guidance_draft"),
    ("Request for comments: removing comparative efficacy study requirement for biosimilars", "guidance_draft"),
    ("Prescribing information format guidance for industry - draft", "guidance_draft"),
    # 최종: 제목에 final 이 없는 형식, 한글 제정·민원인 안내서·일부개정고시
    ("Guidance for Industry: Clinical immunogenicity considerations for biosimilar products", "guidance_final"),
    ("Guideline on similar biological medicinal products containing monoclonal antibodies adopted", "guidance_final"),
    ("동등생물의약품 평가 가이드라인 제정", "guidance_final"),
    ("바이오시밀러 품질평가 민원인 안내서 개정", "guidance_final"),
    ("의약품 품목허가·신고·심사 규정 일부개정고시", "guidance_final"),
    # 최종 가이던스는 safety 보다 먼저 (규칙 순서)
    ("Final guidance: clinical safety and efficacy considerations for biosimilars", "guidance_final"),
    ("Revised guideline on safety and efficacy follow-up of biosimilars", "guidance_final"),
    ("Final guidance on labeling for biosimilar products", "guidance_final"),
    # 안전성 표현
    ("식약처, GLP-1 계열 비만치료제 안전사용정보 안내", "safety"),
    ("Boxed warning added to tocilizumab products", "safety"),
    ("PRAC recommends new warnings for denosumab-containing products", "safety"),
    ("DHPC: risk of hypocalcaemia with denosumab", "safety"),
    ("REMS modification for omalizumab products", "safety"),
    ("트라스투주맙 제제 사용상의 주의사항 변경", "safety"),
    ("인플릭시맙 제제 판매중지 및 사용중지 조치", "safety"),
    # 허가: EU 의견, 부정적 결정, 적응증 추가, 한글 표현
    ("CHMP positive opinion recommending marketing authorisation for adalimumab biosimilar SYN-11", "approval"),
    ("CHMP negative opinion on ustekinumab biosimilar SYN-13", "approval"),
    ("Complete response letter issued for aflibercept biosimilar SYN-14", "approval"),
    ("Withdrawal of application for marketing authorisation: rituximab biosimilar SYN-15", "approval"),
    ("FDA approves labeling update adding new indication for trastuzumab biosimilar SYN-21", "approval"),
    ("아달리무맙 동등생물의약품 허가", "approval"),
    ("리툭시맙 바이오시밀러 품목허가 취소", "approval"),
    # 약가 표현
    ("아달리무맙 바이오시밀러 요양급여 대상 등재", "pricing"),
    ("건강보험 약제 상한금액표 개정 고시", "pricing"),
    ("PBAC outcome: bevacizumab biosimilar recommended for PBS", "pricing"),
    ("Health technology assessment outcome for ustekinumab biosimilars", "pricing"),
    # 실사
    ("바이오의약품 제조업자 행정처분(제조업무정지) 공개", "inspection"),
    ("Recall of GMP certificate for Contoso Biologics site", "inspection"),
    # 과잉 매칭 방지: approved·listing·GMP 가 들어가도 해당 유형이 아님
    ("IND approved for phase 3 comparative study of SYN-22", "other"),
    ("Fee schedule approved for fiscal year", "other"),
    ("임상시험계획 허가 승인 (SYN-24 비교임상)", "other"),
    ("Product listing requirements updated for drug establishments", "other"),
    ("Price of GMP-grade reagents", "pricing"),
    # 일본어 (PMDA 일본어 피드). 모두 지어낸 제목
    ("バイオ後続品の品質・安全性・有効性確保のための指針（案）に関する意見募集", "guidance_draft"),
    ("バイオシミラーの臨床試験に関するガイドライン改正案についてのパブリックコメント", "guidance_draft"),
    ("医薬品製造販売承認申請に関する通知の一部改正（案）への意見の募集について", "guidance_draft"),
    ("指針（案）説明資料の公表", "guidance_draft"),
    ("バイオ後続品への切替えに関する考え方について", "interchangeability"),
    ("バイオ後続品の品質・安全性・有効性確保のための指針の改正について", "guidance_final"),
    ("免疫原性評価に関するガイドラインの制定について", "guidance_final"),
    ("バイオ後続品に関する質疑応答集（Q&A）の発出について", "guidance_final"),
    ("医薬品製造販売承認申請に関する通知の一部改正について", "guidance_final"),
    ("承認申請書の記載方法に関する手引き", "guidance_final"),
    ("トシリズマブ製剤の使用上の注意の改訂について", "safety"),
    ("デノスマブ製剤の添付文書改訂のお知らせ", "safety"),
    ("インフリキシマブ製剤 自主回収（クラスII）のお知らせ", "recall"),
    ("安全性速報（ブルーレター）の発出について", "safety"),
    ("オマリズマブ製剤の出荷停止について", "safety"),
    ("アダリムマブ後続3の製造販売承認について", "approval"),
    ("ウステキヌマブBSの承認取得", "approval"),
    ("トラスツズマブ後続2 効能追加の承認について", "approval"),
    ("薬事審議会 医薬品第二部会 審議結果（ベバシズマブ後続4）", "approval"),
    ("製造販売承認の取消しについて（リツキシマブ後続1）", "approval"),
    ("トラスツズマブ後続2 承認申請の取下げ", "approval"),
    ("GMP適合性調査の結果について", "inspection"),
    ("医薬品製造業者に対する業務停止命令（行政処分）", "inspection"),
    ("海外製造所に対する実地調査の実施について", "inspection"),
    ("アフリベルセプトBSの薬価収載について", "pricing"),
    ("費用対効果評価の結果について（ウステキヌマブ）", "pricing"),
    ("薬価基準の一部改正について", "pricing"),
    ("バイオ後続品の保険適用について", "pricing"),
    # 일본어 과잉 매칭 방지: 안내(案内)·시스템 전환·수거함·세미나·절차 안내·치험·수수료
    ("医薬品の承認審査に関する業務の案内", "other"),
    ("システム切替に伴うサービス停止のお知らせ", "other"),
    ("使用済み医薬品の回収ボックス設置について", "other"),
    ("医療機器の安全性に関するセミナー開催", "other"),
    ("ガイドライン説明会の開催について", "other"),
    ("治験計画届出の手続きについて", "other"),
    ("審査手数料の改定について", "other"),
    ("年末年始の業務について", "other"),
])
def test_topic_rules(title, topic):
    assert detect_topic(title) == topic


@pytest.mark.parametrize("title,expected", [
    ("Follow-on biologic of adalimumab approved", True),
    ("Biocomparable trastuzumab listed", True),
    ("Guideline on similar biological medicinal products", True),
    ("Subsequent entry biologic notice", True),
    ("アダリムマブ後続5の承認について", True),
    ("ウステキヌマブBSの承認取得", True),
    ("バイオ後続品の保険適用について", True),
    # 넓은 표현은 바이오시밀러로 보지 않는다
    ("後続の手続きについて", False),
    ("BS EN ISO standard update", False),
    ("Monthly jobs report", False),
])
def test_biosimilar_synonyms(title, expected):
    assert classify(ann(title), WL).biosimilar is expected


def test_japanese_molecule_alias_raises_priority():
    """PMDA 일본어 공지의 가타카나 성분명도 포트폴리오 일치로 본다."""
    a = classify(ann("トシリズマブ製剤の使用上の注意の改訂について", region="JP"), WL)
    assert a.molecules == ["tocilizumab"]
    assert (a.topic, a.priority) == ("safety", "high")  # safety 5 + JP 2 + 성분 3 = 10


def test_molecule_aliases_from_watchlist():
    """watchlist 의 한글 별칭이 맞으면 영문 INN 으로 일치 처리한다."""
    a = classify(ann("트라스투주맙 제제 사용상의 주의사항 변경", region="KR"), WL)
    assert a.molecules == ["trastuzumab"]
    assert a.topic == "safety"
    assert a.priority == "high"  # safety 5 + KR 2 + 성분 3 = 10


def test_detect_molecules_without_aliases_is_unchanged():
    assert detect_molecules("아달리무맙 허가", ["adalimumab"]) == []
    assert detect_molecules("adalimumab approved", ["adalimumab"]) == ["adalimumab"]


def test_portfolio_molecule_raises_priority():
    hit = classify(ann("Marketing authorisation granted for adalimumab biosimilar SYN-9"), WL)
    miss = classify(ann("Marketing authorisation granted for pembrolizumab biosimilar SYN-9"), WL)
    assert hit.molecules == ["adalimumab"]
    assert hit.score == miss.score + 3
    assert hit.priority == "high"


def test_low_value_item_stays_low():
    a = classify(ann("Updated fee schedule for scientific advice meetings", region="AU"), WL)
    assert a.priority == "low"


def test_classifier_matches_ground_truth_labels():
    """Synthetic records carry a hidden _label; rules should agree on all of them."""
    wrong = []
    for f in FEEDS.glob("*.json"):
        for item in json.loads(f.read_text(encoding="utf-8"))["items"]:
            got = detect_topic(item["title"])
            if got != item["_label"]:
                wrong.append((item["title"], item["_label"], got))
    assert not wrong, wrong


def test_dedupe_within_batch_and_across_runs(tmp_path):
    items = FixtureSource(FEEDS).fetch()
    store = SeenStore(tmp_path / "seen.json")
    first = store.filter_new(items)
    assert len(first) < len(items)  # re-posts removed
    store.commit()
    assert SeenStore(tmp_path / "seen.json").filter_new(items) == []


def test_end_to_end_writes_reports(tmp_path):
    items = run(FEEDS, ROOT / "tests/fixtures/watchlist.toml", tmp_path, "2026-11-18", None, "2026-11-24")
    assert items
    md = (tmp_path / "digest_2026-11-24.md").read_text(encoding="utf-8")
    assert "합성 데이터" in md
    slack = json.loads((tmp_path / "slack_2026-11-24.json").read_text(encoding="utf-8"))
    assert slack["blocks"]
    assert (tmp_path / "digest_2026-11-24.html").exists()


def test_recall_scores_like_safety_but_goes_to_qa():
    """회수(품질 결함)는 안전성과 가중치가 같아 등급이 그대로고, 담당 · 권장 조치 · 체크리스트만 QA 쪽이다. 저장소 기본 설정도 같다."""
    for wl in (WL, load_watchlist(ROOT / "config/watchlist.toml")):
        assert wl["topics"]["recall"][0] == wl["topics"]["safety"][0]
        assert wl["topics"]["recall"][1].startswith("QA") and all(line.split(":")[0] in ("QA", "RA") for line in wl["checklists"]["recall"])
    r = classify(ann("SYN Pharma Issues Voluntary Nationwide Recall of One Lot of SYN-12 Capsules"), WL)
    s = classify(ann("Safety communication: updated labeling for SYN products"), WL)
    assert (r.topic, s.topic) == ("recall", "safety") and (r.score, r.priority) == (s.score, s.priority) == (8, "medium")
    assert (r.owner, r.action) == tuple(WL["topics"]["recall"][1:]) and (r.owner, r.action) != (s.owner, s.action)
    body = classify(ann("SYN-12 Powder USP: Deficiencies in Good Manufacturing Practices", summary="Quality concerns of affected lots."), WL)
    assert body.topic == "recall"                                    # 제목에 유형 단어가 없으면 본문의 회수 표현으로


def test_rate_scores_whatever_topic_and_flags_are_set():
    """rate 는 이미 정해진 유형·시장·성분·바이오시밀러 언급만 보고 점수를 낸다 (classify 와 홈페이지가 같은 식을 쓴다)."""
    a = ann("no keyword in this title", region="KR")
    a.topic, a.molecules, a.biosimilar = "safety", ["adalimumab"], True
    rate(a, WL)
    assert (a.score, a.priority) == (5 + 2 + 3 + 2, "high") and (a.owner, a.action) == tuple(WL["topics"]["safety"][1:])
    b = ann("no keyword in this title", region="ZZ")
    b.topic = "not-a-topic"
    rate(b, WL)
    assert (b.score, b.priority, b.action) == (1 + 1, "low", WL["topics"]["other"][2])      # 모르는 유형·시장은 기타·1점
    c = classify(ann("Interchangeable designation granted for denosumab biosimilar"), WL)
    assert (c.score, c.priority) == (rate(c, WL).score, c.priority)                          # 다시 매겨도 같은 값
