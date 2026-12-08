"""Read-only result review: keep model judgments and source evidence distinct."""

import streamlit as st


FILTERS = ("전체", "함께 묶인 항목", "단독 항목", "확인이 필요한 항목")


def review_reasons(group: dict, requirements: dict, pairs: list[dict]) -> list[str]:
    """Explain review flags without treating a missing judgment as 'unrelated'."""
    members = set(group["req_ids"])
    reasons = []
    if any(pair.get("status") != "ok" and members.intersection(
            (pair["req_a_id"], pair["req_b_id"])) for pair in pairs):
        reasons.append("비교 실패")
    if group.get("summary_status") == "fallback":
        reasons.append("요약 대체")
    if any(requirements[req_id].get("warnings") for req_id in members):
        reasons.append("추출 확인")
    if any(not requirements[req_id].get("source_location") for req_id in members):
        reasons.append("원문 위치 확인")
    if len(members) > 1 and len({requirements[r]["req_text"] for r in members}) > 1:
        reasons.append("조건 대조")
    if group.get("warnings") and not reasons:
        reasons.append("알림 확인")
    return reasons


def filter_groups(groups: list[dict], requirements: dict, pairs: list[dict],
                  category: str, query: str) -> list[dict]:
    terms = query.casefold().split()
    result = []
    for group in groups:
        count = len(group["req_ids"])
        if category == FILTERS[1] and count < 2:
            continue
        if category == FILTERS[2] and count != 1:
            continue
        if category == FILTERS[3] and not review_reasons(group, requirements, pairs):
            continue
        values = [group["group_id"], group["group_name"], group["summary"]]
        for req_id in group["req_ids"]:
            row = requirements[req_id]
            values.extend(str(row.get(key, "")) for key in (
                "req_id", "source_req_id", "req_text", "doc_name", "source_location"))
        haystack = " ".join(values).casefold()
        if all(term in haystack for term in terms):
            result.append(group)
    return result


def related_pairs(group: dict, pairs: list[dict], *, internal: bool) -> list[dict]:
    members = set(group["req_ids"])
    return [pair for pair in pairs if (
        (pair["req_a_id"] in members and pair["req_b_id"] in members) if internal else
        ((pair["req_a_id"] in members) != (pair["req_b_id"] in members)))]


def pair_label(pair: dict) -> str:
    return pair.get("pred_label", "판정 없음") if pair.get("status") == "ok" else "비교 실패"


def render_source(row: dict) -> None:
    with st.container(border=True):
        st.caption(" · ".join(filter(None, (
            row["req_id"], row.get("source_req_id"), row.get("source_location") or "위치 미상"))))
        st.text(row["req_text"])
        for warning in row.get("warnings", []):
            st.warning(warning)
        if row.get("raw_req_text", row["req_text"]) != row["req_text"]:
            with st.expander("정리 전 추출 본문"):
                st.text(row["raw_req_text"])


def render_pair_detail(pair: dict, requirements: dict) -> None:
    st.caption(f"{pair['req_a_id']} ↔ {pair['req_b_id']} · {pair_label(pair)}")
    if pair.get("status") != "ok":
        st.error("이 비교는 완료되지 않았습니다. 무관 판정이 아닙니다.")
        st.text(pair.get("error") or "오류 상세 정보 없음")
    elif pair.get("explanation_status") == "not_requested":
        st.info("관계만 판정한 결과입니다. 이 쌍의 상세 설명은 생성하지 않았습니다.")
    else:
        st.markdown("**모델이 작성한 판정 이유**")
        st.text(pair.get("pred_reason") or "저장된 설명이 없습니다.")
        st.markdown("**판정된 조건 차이**")
        st.text(pair.get("pred_diff_conditions") or "저장된 설명이 없습니다.")
        if pair.get("decision_source") == "bidirectional_equivalent":
            st.caption("문장 순서를 바꾼 비교에서도 같은 의무·조건으로 판정해 조건 차이를 ‘없음’으로 표시했습니다.")
        if pair.get("decision_source") == "counterexample_equivalent":
            st.caption("두 순서 모두에서 같은 의무이며 실제 조건 차이가 없다고 판단했습니다. 원문과 시간 표현의 비교용 변환 내역은 결과 JSON에 보존됩니다.")
        if pair.get("equivalence_review", {}).get("status") == "failed_kept_v2":
            st.warning("동등성 추가 검토에 실패해 이전 의미·업무 흐름 판정을 유지했습니다. 상세 오류는 결과 JSON에서 확인할 수 있습니다.")
        if pair.get("equivalence_review", {}).get("status") == "calendar_context_kept_v2":
            st.caption("영업일·근무일은 달력 조건이 필요하므로 추가 중복 확정을 생략하고 이전 의미·업무 흐름 판정을 유지했습니다.")
        if pair.get("equivalence_review", {}).get("status") == "time_anchor_kept_v2":
            st.caption("명시된 시간 기준 표현이 달라 추가 중복 확정을 생략하고 이전 의미·업무 흐름 판정을 유지했습니다.")
        if pair.get("semantic_review", {}).get("status") == "failed_kept_primary":
            st.warning("추가 검토에 실패해 1차 판정을 유지했습니다. 상세 오류는 결과 JSON에서 확인할 수 있습니다.")
        if pair.get("decision_evidence_order") == "reverse":
            st.caption(f"이 근거의 A는 {pair['req_b_id']}, B는 {pair['req_a_id']}입니다. 아래 원문도 이 순서로 표시합니다.")
        st.caption("위 설명은 모델의 판단입니다. 아래 원문과 대조해 주세요.")
    left_id, right_id = pair["req_a_id"], pair["req_b_id"]
    if pair.get("decision_evidence_order") == "reverse":
        left_id, right_id = right_id, left_id
    left, right = st.columns(2)
    with left:
        render_source(requirements[left_id])
    with right:
        render_source(requirements[right_id])


def render_summary(group: dict, requirements: dict) -> None:
    status = group.get("summary_status")
    if status == "fallback":
        st.warning("모델의 핵심 내용 선택에 실패해, 원문에서 고른 대체 내용을 표시합니다.")
    else:
        st.caption("모델이 선택한 원문 발췌입니다. 새로운 문장으로 재작성한 요약이 아닙니다."
                   if status == "model_selected" else "원문에서 발췌한 내용입니다.")
    st.markdown("**핵심 내용**")
    st.text(group["summary"])
    if len(group["req_ids"]) > 1:
        st.markdown("**함께 확인할 조건**")
        st.caption("요구사항별로 보존한 원문입니다. 아래 항목 모두가 확정된 의미 차이는 아닙니다.")
        st.text(group["diff_conditions"])
    else:
        st.caption("단독 항목으로 남았습니다. 다른 모든 요구사항과 무관하다는 뜻은 아닙니다.")
        if group.get("source_unit_count", 0) > len(group.get("summary_unit_ids", [])):
            st.text(group["diff_conditions"])
    for warning in group.get("warnings", []):
        st.warning(warning)
    with st.expander("이 그룹의 원문 위치"):
        for req_id in group["req_ids"]:
            row = requirements[req_id]
            st.text(" · ".join(filter(None, (req_id, row.get("source_req_id"),
                                            row.get("doc_name"), row.get("source_location") or "위치 미상"))))


def render_reason(group: dict, pairs: list[dict], requirements: dict) -> None:
    internal = related_pairs(group, pairs, internal=True)
    if len(group["req_ids"]) > 1:
        st.info(f"그룹 안의 모든 조합 {len(internal)}쌍이 ‘중복’ 또는 ‘유사·관련’으로 판정되어 함께 묶였습니다.")
        st.caption("중복: 핵심 요구와 조건이 같음 · 유사·관련: 기능이 겹치거나, 명시된 상태·산출물로 직접 연결됨")
    elif related_pairs(group, pairs, internal=False):
        st.info("다른 그룹의 모든 구성원과 관련된다는 조건을 충족하지 못해 단독으로 남았습니다.")
    if internal:
        st.dataframe([{"요구사항 A": pair["req_a_id"], "요구사항 B": pair["req_b_id"],
                       "모델 판정": pair_label(pair)} for pair in internal], hide_index=True, width="stretch")
        choice = st.selectbox("원문과 함께 볼 비교", range(len(internal)),
                              key="review_internal_pair_" + group["group_id"],
                              format_func=lambda index: (
                                  f"{internal[index]['req_a_id']} ↔ {internal[index]['req_b_id']} · "
                                  f"{pair_label(internal[index])}"))
        render_pair_detail(internal[choice], requirements)
    external = related_pairs(group, pairs, internal=False)
    if external:
        with st.expander("다른 그룹과의 비교 확인", expanded=not internal):
            st.caption("일부 항목끼리 관련되어도, 합쳐질 그룹의 모든 조합이 관련되어야 같은 그룹이 됩니다.")
            # Prioritize failures and related edges, keeping unrelated judgments available.
            ordered = sorted(external, key=lambda row: (
                0 if row.get("status") != "ok" else 2 if row.get("pred_label") == "무관" else 1,
                row["req_a_id"], row["req_b_id"]))
            choice = st.selectbox("다른 그룹과 대조할 비교", range(len(ordered)),
                                  key="review_external_pair_" + group["group_id"],
                                  format_func=lambda index: (
                                      f"{ordered[index]['req_a_id']} ↔ {ordered[index]['req_b_id']} · "
                                      f"{pair_label(ordered[index])}"))
            render_pair_detail(ordered[choice], requirements)
    elif not internal:
        st.caption("문서에 요구사항이 한 건뿐이므로 쌍 비교를 실행하지 않았습니다.")


def render_result(result: dict, requirements: list[dict]) -> None:
    groups, pairs, stats = result["groups"], result["pair_results"], result["stats"]
    by_id = {row["req_id"]: row for row in requirements}
    grouped = sum(len(group["req_ids"]) > 1 for group in groups)
    review_count = sum(bool(review_reasons(group, by_id, pairs)) for group in groups)
    st.subheader("분석 결과 검토")
    if stats["failed_pairs"]:
        st.warning(f"일부 비교를 완료하지 못했습니다. 실패한 {stats['failed_pairs']}쌍은 그룹을 묶는 근거에서 제외했습니다.")
    else:
        st.success(f"요구사항 {stats['requirement_count']}건의 비교를 완료했습니다. 그룹을 선택해 원문과 대조하세요.")
    columns = st.columns(4)
    for column, label, value, help_text in zip(columns,
            ("추출한 요구사항", "함께 묶인 그룹", "단독 항목", "확인이 필요한 그룹"),
            (stats["requirement_count"], grouped, len(groups) - grouped, review_count),
            ("업로드한 문서에서 추출한 개수", "요구사항 두 건 이상을 포함한 그룹", "요구사항 한 건만 포함한 그룹",
             "비교 실패·요약 대체·추출 경고·위치 누락 또는 서로 다른 원문이 있는 그룹. 정확도 점수가 아닙니다.")):
        column.metric(label, value, help=help_text, border=True)
    st.caption(f"전체 {len(groups)}개 그룹 · 비교 {stats['successful_pairs']}/{stats['pair_count']}쌍 완료 · "
               f"분석 {stats['elapsed_seconds']:.1f}초 · 아래 표시는 검토 안내이며 승인·정확도 점수가 아닙니다.")
    controls = st.columns([2, 3])
    category = controls[0].selectbox("볼 항목", FILTERS, key="review_filter")
    query = controls[1].text_input("요구사항 검색", placeholder="원문 번호, 키워드, 페이지", key="review_query")
    visible = filter_groups(groups, by_id, pairs, category, query)
    st.caption(f"조건에 맞는 그룹 {len(visible)} / {len(groups)}개")
    if visible:
        lookup = {group["group_id"]: group for group in visible}
        if st.session_state.get("review_group") not in lookup:
            st.session_state["review_group"] = visible[0]["group_id"]

        def group_label(group_id):
            group = lookup[group_id]
            flags = review_reasons(group, by_id, pairs)
            return (f"{group_id} · {len(group['req_ids'])}건 · {group['group_name']}"
                    + (" · " + ", ".join(flags) if flags else ""))

        selected = st.selectbox("검토할 그룹", list(lookup), key="review_group", format_func=group_label)
        group = lookup[selected]
        st.text(group["group_name"])
        st.caption(f"{group['group_id']} · 포함 항목: {', '.join(group['req_ids'])}")
        reasons = review_reasons(group, by_id, pairs)
        if reasons:
            st.caption("확인할 내용: " + " · ".join(reasons))
        summary_tab, reason_tab, source_tab = st.tabs(["핵심 내용과 조건", "묶인 근거", "원문 대조"])
        with summary_tab:
            render_summary(group, by_id)
        with reason_tab:
            render_reason(group, pairs, by_id)
        with source_tab:
            st.caption("왼쪽과 오른쪽 원문을 비교하세요. 수치·기간·대상·예외 조건을 함께 확인하면 좋습니다.")
            members = group["req_ids"]
            if len(members) == 1:
                render_source(by_id[members[0]])
            else:
                left, right = st.columns(2)
                with left:
                    first = st.selectbox("왼쪽 원문", members, key="review_left_" + selected)
                    render_source(by_id[first])
                with right:
                    second = st.selectbox("오른쪽 원문", [item for item in members if item != first],
                                          key="review_right_" + selected)
                    render_source(by_id[second])
    else:
        st.info("검색 조건에 맞는 그룹이 없습니다. 검색어를 지우거나 ‘전체’를 선택해 주세요.")
    failed = [pair for pair in pairs if pair.get("status") != "ok"]
    if failed:
        with st.expander(f"비교하지 못한 쌍 {len(failed)}건"):
            st.caption("실패는 무관 판정이 아닙니다. 아래 오류와 원문을 확인한 후 분석 설정을 조정해 다시 실행할 수 있습니다.")
            selected = st.selectbox("실패한 비교", range(len(failed)), key="review_failed_pair",
                                    format_func=lambda index: f"{failed[index]['req_a_id']} ↔ {failed[index]['req_b_id']}")
            render_pair_detail(failed[selected], by_id)
    if result.get("warnings"):
        with st.expander(f"전체 분석 알림 {len(result['warnings'])}건"):
            for warning in result["warnings"]:
                st.text(warning)
    with st.expander("실행 정보"):
        run = result.get("run", {})
        st.caption("모델: " + str(run.get("model", {}).get("model_id", "실행 결과 JSON 참고")))
        counts = run.get("pair_explanation_counts", {})
        st.caption(f"관계만 판정 {counts.get('not_requested', 0)}쌍 · 상세 설명 생성 {counts.get('generated', 0)}쌍")
        st.caption("상세 설명이 없는 것은 설명을 생성하지 않았다는 뜻이며, ‘조건 차이 없음’이라는 뜻이 아닙니다.")
        for key, label in (("pair_inference_seconds", "쌍 비교"), ("summary_seconds", "그룹 핵심 내용 선택")):
            if key in stats:
                st.text(f"{label}: {stats[key]:.1f}초")
