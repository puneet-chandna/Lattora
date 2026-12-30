"""The plain words of the details page: every exact text has one, and it says the same."""
import re
import unittest
import unittest.mock

from lattora_words import NOTES, REPLAY, check, fact, note, said
import test_cloudsim_results

JARGON = re.compile(r'BCa|bootstrap|Holm|SLA|RSS|heap|[Cc]loudlet|REPL|RECORDED|NOT_|CLAIM|hash|[Vv]alidat|superior|feasib|infer|descriptive|provenance|CI\b|\bR\d|\bN\d')


class WordTests(unittest.TestCase):
    def summaries(self):
        """The summaries of all profiles that the tests of cloudsim_results build."""
        found, build = [], test_cloudsim_results.importlib.import_module('cloudsim_results').build_result_summary

        def seen(metadata):
            found.append(build(metadata))
            return found[-1]
        cases = unittest.defaultTestLoader.loadTestsFromTestCase(test_cloudsim_results.ResultSummaryTests)
        with unittest.mock.patch('cloudsim_results.build_result_summary', seen):
            result = unittest.TestResult()
            cases.run(result)
        self.assertTrue(result.wasSuccessful())
        return found

    def test_every_sentence_of_a_summary_has_plain_words(self):
        texts = {}
        for summary in self.summaries():
            for name, value in summary['overview']:
                texts[name, value] = ' '.join(fact(name, value))
            for entry in summary['checks']:
                texts[entry['label'], entry['status'], entry['detail']] = ' '.join(check(entry)[:2])
            for text in summary['notes']:
                texts[text] = note(text)
        self.assertGreater(len(texts), 20)
        for exact, words in texts.items():
            self.assertIsNone(JARGON.search(words.replace('lattora validate RUN', '')), (exact, words))

    def test_what_the_second_program_repeated(self):
        base = 'The per-run Python validator passed; recorded outcome.'
        for replay, words in (('REPLAYED: all 4 searches (520 evaluations) and their final placements match an independent replay from the recorded seeds', 'repeated every search from the recorded seeds (4, with 520 tries)'),
                              ('CHECKED: this run contains no search to replay', 'no search that it could repeat'), ('CHECKED, NOT REPLAYED: replaying needs up to 9 steps, above the limit of 8; validate with --replay to replay it anyway', 'did not repeat'),
                              ('CHECKED, NOT FULLY REPLAYED: 1 of 3 searches replayed exactly; left open: HO from evaluation 3 (a tie)', 'repeated 1 of 3 searches exactly. The others are open: HO'),
                              ('REPEATED 6 of 6 cases with equal rows; traces drawn again', 'repeated 6 of 6 cases and got the same rows. It also drew the VMs again.'),
                              ('REPEATED 2 of 6 cases with equal rows and 4 by following some recorded plans; search rounds: 9 repeated, 3 only checked (3 a tie)', 'In 4 cases it followed some of the recorded plans instead. It repeated 9 searches and only checked the result of 3.')):
            title, text, passed = check({'label': 'Independent validation', 'status': 'RECORDED_PASS', 'detail': f'{base} {replay}.'})
            self.assertTrue(passed)
            self.assertIn(words, text)
            self.assertNotIn('..', text)

    def test_a_check_that_was_not_made_is_never_called_passed(self):
        for label, status in (('Hypothesis tests', 'NOT_APPLICABLE'), ('Build verification', 'NOT_RUN'), ('Build verification', 'FAILED'), ('Release verification', 'UNKNOWN'), ('Something new', 'UNKNOWN')):
            self.assertIsNone(check({'label': label, 'status': status, 'detail': 'x'})[2])

    def test_numbers_and_unknown_sentences_stay(self):
        self.assertEqual(note('Lowest observed mean energy: HO, GA · 95.20 kJ.'), 'HO, GA needed the least energy on average: 95.20 kJ.')
        self.assertIn('of those that placed every set of VMs: 95.20 kJ', note('Lowest observed mean energy: HO, GA · 95.20 kJ.', True))
        self.assertIn('4,186.39 kJ (2.60 %) less energy. Every VM ended the same way, with 0.04 % less work done.',
                      note('Replication 0, Drain against None: 4,186.39 kJ (2.60 %) less energy (same outcome for every VM, 0.04 % less work done).'))
        self.assertEqual(note('A new sentence.'), 'A new sentence.')
        self.assertEqual(said(REPLAY, 'x'), 'x')
        self.assertEqual(fact('New', '1'), ('New', '1'))
        self.assertTrue(NOTES)


if __name__ == '__main__':
    unittest.main()
