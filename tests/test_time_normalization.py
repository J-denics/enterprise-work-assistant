import unittest
from src.time_normalization import normalize_time, contains_business_days, different_explicit_time_anchors


class TimeNormalizationTests(unittest.TestCase):
    def test_explicit_reference_events_and_before_after_are_not_erased(self):
        self.assertTrue(different_explicit_time_anchors("작업 요청 후 12시간 이내 처리", "작업 승인 후 12시간 이내 처리"))
        self.assertTrue(different_explicit_time_anchors("작업 시작 전 5분 알림", "작업 시작 후 5분 알림"))
        self.assertFalse(different_explicit_time_anchors("작업 요청 후 1시간 이내 처리", "작업 요청 이후 60분 안에 처리"))
        self.assertFalse(different_explicit_time_anchors("장애 발생 후 5분 이내 전송", "장애가 발생하면 5분 안에 전송"))
        self.assertFalse(different_explicit_time_anchors("파일 전송은 3초 이내", "문서 전송은 3초 이내"))

    def test_business_days_need_calendar_context(self):
        for text in ("2영업일", "3 근무일", "영업일 기준 4일"):
            self.assertTrue(contains_business_days(text))
        self.assertFalse(contains_business_days("48시간 또는 이틀"))

    def test_clock_aliases_and_noon_midnight(self):
        self.assertEqual(normalize_time("새벽 2시에 백업")['text'], "02:00에 백업")
        self.assertEqual(normalize_time("오전 2시에 백업")['text'], "02:00에 백업")
        self.assertEqual(normalize_time("오전 12시 / 오후 12시 / 오후 3시 30분 / 15시 30분")['text'],
                         "00:00 / 12:00 / 15:30 / 15:30")
        self.assertEqual(normalize_time("오후 2시")['text'], "14:00")

    def test_duration_values_and_bounds(self):
        self.assertEqual(normalize_time("48시간 이내 / 이틀 안에 / 1500밀리초 이내 / 1.5초 안에")['text'],
                         "172800초 이내 / 172800초 이내 / 1.5초 이내 / 1.5초 이내")
        self.assertEqual(normalize_time("72시간이다. 사흘 동안 유효")['text'], "259200초이다. 259200초 동안 유효")
        self.assertEqual(normalize_time("5분 미만 / 5분 이내 / 5분마다")['text'], "300초 미만 / 300초 이내 / 300초마다")

    def test_calendar_business_and_ambiguous_not_silently_equated(self):
        for text in ("2026년 6월 3일", "매월 2일", "2영업일 이내", "영업일 기준 2일 이내", "한 달", "1개월",
                     "2시", "오후 25시 30분", "새벽 13시", "오전 2시 70분", "-5분", "1,000초", "하루 책방",
                     "1e3시간", "1 ~ 2시간", "1 또는 2시간", "2시간 30분", "1분30초", "제 3일", "3일"):
            with self.subTest(text=text):
                self.assertEqual(normalize_time(text)['text'], text)

    def test_original_offsets_and_non_time_constraints_are_preserved(self):
        text = "관리자만 오전 2시 30분에 실행. 2시간 안에 완료하고 비밀번호 또는 보안키 확인을 금지한다."
        result = normalize_time(text)
        self.assertEqual(result['text'], "관리자만 02:30에 실행. 7200초 이내 완료하고 비밀번호 또는 보안키 확인을 금지한다.")
        self.assertTrue(result['changes'])
        for item in result['changes']:
            self.assertEqual(text[item['start']:item['end']], item['source'])


if __name__ == '__main__':
    unittest.main()
