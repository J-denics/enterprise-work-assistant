"""Check review navigation against the real grouping pipeline (no model download)."""

import copy
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from src import app
from src.analysis import analyze_requirements
from src.result_view import FILTERS, filter_groups, pair_label, review_reasons


def review_fixture():
    requirements = [{"req_id": f"R{i}", "source_req_id": f"SER-00{i}",
                     "req_text": text, "source_location": f"p.{i}", "doc_name": "test.pdf"}
                    for i, text in enumerate(("접속 기록은 1년 보관한다.", "접속 기록은 3년 보관한다.",
                                               "백업 이력은 3년 보관한다.", "월간 보고서를 제출한다."), 1)]

    class Classifier:
        metadata = {"test_double": True}

        def predict_relations(self, pairs, batch_size=4):
            result = []
            for pair in pairs:
                key = (pair["req_a_id"], pair["req_b_id"])
                if key == ("R3", "R4"):
                    result.append({**pair, "status": "error", "error": "입력 토큰 초과"})
                else:
                    label = "유사·관련" if key in {("R1", "R2"), ("R2", "R3")} else "무관"
                    result.append({**pair, "status": "ok", "pred_label": label, "pred_reason": "",
                                   "pred_diff_conditions": "", "explanation_status": "not_requested",
                                   "response_format": "label_prefix", "error": ""})
            return result

        def generate_group_summary(self, rows):
            raise ValueError("테스트용 요약 선택 실패")

    return analyze_requirements(requirements, Classifier())


class ResultReviewTests(unittest.TestCase):
    def setUp(self):
        self.result = review_fixture()
        self.rows = {row["req_id"]: row for row in self.result["requirements"]}

    def screen(self):
        at = AppTest.from_string(
            "import streamlit as st\nfrom src.app import render_analysis\n"
            "render_analysis(st.session_state['fixture'], st.session_state['fixture']['requirements'])")
        at.session_state["fixture"] = copy.deepcopy(self.result)
        at.run()
        self.assertFalse(at.exception)
        return at

    def test_search_matches_original_id_location_and_body(self):
        groups, pairs = self.result["groups"], self.result["pair_results"]
        found = filter_groups(groups, self.rows, pairs, FILTERS[0], "ser-002 3년")
        self.assertEqual([group["req_ids"] for group in found], [["R1", "R2"]])
        self.assertEqual(len(filter_groups(groups, self.rows, pairs, FILTERS[2], "p.3")), 1)
        self.assertFalse(filter_groups(groups, self.rows, pairs, FILTERS[1], "월간"))

    def test_review_flags_keep_failure_fallback_and_condition_review_separate(self):
        groups, pairs = self.result["groups"], self.result["pair_results"]
        self.assertEqual(review_reasons(groups[0], self.rows, pairs), ["요약 대체", "조건 대조"])
        self.assertEqual(review_reasons(groups[1], self.rows, pairs), ["비교 실패"])
        failed = next(pair for pair in pairs if pair["status"] != "ok")
        self.assertEqual(pair_label({**failed, "pred_label": "무관"}), "비교 실패")

    def test_navigation_does_not_rerun_inference_or_change_download_data(self):
        with patch.object(app, "run_analysis", side_effect=AssertionError("must not infer while reviewing")):
            at = self.screen()
            at.selectbox(key="review_filter").set_value(FILTERS[2]).run()
            self.assertEqual(at.selectbox(key="review_group").value, "GROUP-002")
            at.text_input(key="review_query").set_value("월간").run()
            self.assertEqual(at.selectbox(key="review_group").value, "GROUP-003")
            at.download_button[1].click().run()
            self.assertFalse(at.exception)
            self.assertEqual(at.session_state["fixture"], self.result)
            self.assertEqual(len(at.download_button), 2)

    def test_empty_search_has_recovery_and_keeps_all_downloads(self):
        at = self.screen()
        at.text_input(key="review_query").set_value("존재하지 않는 문장").run()
        self.assertFalse(at.exception)
        self.assertTrue(any("검색 조건에 맞는 그룹이 없습니다" in item.value for item in at.info))
        self.assertEqual(len(at.download_button), 2)
        at.text_input(key="review_query").set_value("").run()
        self.assertFalse(at.exception)
        self.assertEqual(at.selectbox(key="review_group").value, "GROUP-001")

    def test_missing_explanation_and_failed_comparison_are_not_no_difference(self):
        at = self.screen()
        self.assertTrue(any("상세 설명은 생성하지 않았습니다" in item.value for item in at.info))
        self.assertTrue(any("대체 내용" in item.value for item in at.warning))
        self.assertTrue(any("무관 판정이 아닙니다" in item.value for item in at.error))
        self.assertFalse(any(item.value == "없음" for item in at.text))

    def test_singleton_retains_related_external_edge_without_overclaim(self):
        at = self.screen()
        at.selectbox(key="review_group").set_value("GROUP-002").run()
        self.assertFalse(at.exception)
        self.assertTrue(any("무관하다는 뜻은 아닙니다" in item.value for item in at.caption))
        external = at.selectbox(key="review_external_pair_GROUP-002")
        self.assertTrue(any("R2 ↔ R3 · 유사·관련" == label for label in external.options))

    def test_side_by_side_cannot_show_same_source_and_analysis_reset_clears_filters(self):
        at = self.screen()
        at.selectbox(key="review_left_GROUP-001").set_value("R2").run()
        self.assertFalse(at.exception)
        self.assertEqual(at.selectbox(key="review_right_GROUP-001").value, "R1")
        state = {"analysis_result": self.result, "review_filter": FILTERS[1], "review_left_GROUP-001": "R2",
                 "requirements": self.result["requirements"]}
        with patch.object(app.st, "session_state", state):
            app.clear_analysis()
        self.assertEqual(set(state), {"requirements"})

    def test_reversed_review_evidence_matches_the_displayed_source_order(self):
        pair = self.result["pair_results"][0]
        pair.update(pred_reason="A가 B의 결과를 사용한다.", pred_diff_conditions="A / B",
                    explanation_status="generated", decision_evidence_order="reverse",
                    semantic_review={"status": "failed_kept_primary"})
        at = AppTest.from_string("import streamlit as st\nfrom src.result_view import render_pair_detail\n"
                                "render_pair_detail(st.session_state['pair'], st.session_state['rows'])")
        at.session_state["pair"], at.session_state["rows"] = pair, self.rows
        at.run()
        self.assertFalse(at.exception)
        self.assertTrue(any("A는 R2, B는 R1" in item.value for item in at.caption))
        self.assertTrue(any("1차 판정을 유지" in item.value for item in at.warning))
        self.assertEqual(at.columns[0].text[0].value, self.rows["R2"]["req_text"])
        self.assertEqual(at.columns[1].text[0].value, self.rows["R1"]["req_text"])

    def test_equivalence_failure_is_visible_without_hiding_sources(self):
        pair = self.result["pair_results"][0]
        pair.update(pred_reason="기존 근거", pred_diff_conditions="기존 차이", explanation_status="generated",
                    equivalence_review={"status": "failed_kept_v2"})
        at = AppTest.from_string("import streamlit as st\nfrom src.result_view import render_pair_detail\n"
                                "render_pair_detail(st.session_state['pair'], st.session_state['rows'])")
        at.session_state["pair"], at.session_state["rows"] = pair, self.rows
        at.run()
        self.assertFalse(at.exception)
        self.assertTrue(any("동등성 추가 검토에 실패" in item.value for item in at.warning))
        self.assertEqual(at.columns[0].text[0].value, self.rows["R1"]["req_text"])
        self.assertEqual(at.columns[1].text[0].value, self.rows["R2"]["req_text"])


if __name__ == "__main__":
    unittest.main()
