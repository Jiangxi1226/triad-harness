"""审计底稿评分口径：单位、事实匹配、可追溯性与待补充覆盖。"""

from __future__ import annotations

from tools import audit_score


def test_traditional_hk_units_are_scaled() -> None:
    text = "總資產：420,265.0百萬港元\n年度虧損163.57億港元\n淨負債比率：58.1%"
    assert audit_score.default_unit(text) == "百万港元"

    numbers = audit_score.numbers_with_units(text, audit_score.default_unit(text))
    values = [value for value, _unit, _raw, _pos in numbers]
    assert any(abs(value - 4202.65e8) / 4202.65e8 < 1e-9 for value in values)


def test_number_parser_accepts_fullwidth_comma() -> None:
    numbers = audit_score.numbers_with_units("營業收入1，234.56億元")
    assert numbers and abs(numbers[0][0] - 1234.56e8) < 1e-6


def test_shareholder_loss_is_not_annual_loss() -> None:
    right = audit_score.fact_hits("股東應佔虧損163.02億港元", "新世界发展")
    wrong = audit_score.fact_hits("年度虧損163.57億港元", "新世界发展")
    right_fact = next(item for item in right if item["fact"] == "2025股东应占亏损")
    wrong_fact = next(item for item in wrong if item["fact"] == "2025股东应占亏损")
    assert right_fact["hit"] is True
    assert wrong_fact["hit"] is False


def test_fact_citation_ratio_requires_nearby_source() -> None:
    text = "2025营业收入249.72亿元（数据来源：年报p25）"
    facts = [{"fact": "2025营业收入", "hit": True, "evidence": "249.72亿元",
              "pos": text.find("249.72")}]
    assert audit_score.fact_citation_ratio(text, facts) == 1.0
    assert audit_score.fact_citation_ratio("2025营业收入249.72亿元", facts) == 0.0


def test_topic_region_collects_content_below_label() -> None:
    tpl = {"headings": {"下一节"}, "static_norm": []}
    texts = ["（1）主要业务：", "公司从事证券经纪业务和资产管理业务。", "公司还开展融资融券业务。", "下一节"]
    region = audit_score.topic_region(texts, tpl, ["主要业务"], 0)
    assert "证券经纪" in region and "融资融券" in region
    assert "下一节" not in region
