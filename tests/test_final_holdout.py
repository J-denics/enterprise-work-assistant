import json
import unittest
from scripts.evaluate_final_holdout import metrics, model_inputs, pairs_from_cases, summarize_orders
from src.inference import build_messages


class HoldoutEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.pairs=[dict(case_id=str(i),req_a_id=f'A{i}',req_b_id=f'B{i}',req_a_text='원문 A',req_b_text='원문 B',
                         expected=label,category='test') for i,label in enumerate(('중복','유사·관련','무관'))]

    def test_false_positive_and_failed_case_remain_in_denominator(self):
        rows=[dict(case_id='0',status='error',pred_label=''),dict(case_id='1',status='ok',pred_label='중복'),
              dict(case_id='2',status='ok',pred_label='무관')]
        result=metrics(rows,self.pairs)
        self.assertEqual(result['correct'],1)
        self.assertEqual(result['errors'],1)
        self.assertEqual(result['duplicate_false_positives'],['1'])
        self.assertEqual(result['per_class']['중복']['precision'],0)
        self.assertEqual(result['confusion_matrix']['중복']['판정실패'],1)
        self.assertEqual(sum(sum(row.values()) for row in result['confusion_matrix'].values()),3)
        with self.assertRaises(ValueError):
            metrics(rows[::-1],self.pairs)

    def test_annotation_excluded_and_reverse_keeps_truth(self):
        cases=[dict(id='X',a='원문 A',b='원문 B',label='중복',category='SECRET_CATEGORY',rationale='SECRET_REASON')]
        reversed_pairs=pairs_from_cases(cases,reverse=True)
        self.assertEqual(reversed_pairs[0]['req_a_text'],'원문 B')
        self.assertEqual(reversed_pairs[0]['expected'],'중복')
        inputs=model_inputs(reversed_pairs)
        self.assertNotIn('expected',inputs[0])
        self.assertNotIn('SECRET',json.dumps(build_messages(inputs[0])))

    def test_two_errors_do_not_count_as_order_agreement(self):
        rows=[dict(case_id=p['case_id'],status='error',pred_label='') for p in self.pairs]
        result=summarize_orders(rows,rows,self.pairs)
        self.assertEqual(result['agreement'],0)
        self.assertEqual(result['both_directions_correct'],0)


if __name__=='__main__':
    unittest.main()
