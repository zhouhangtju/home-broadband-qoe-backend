import unittest
from predict.run_predict import run_p1


class TestP1(unittest.TestCase):
    def test_run_p1(self):
        date_time_str = "20260801"
        p1_args = run_p1(date_time_str)
        self.assertIsNotNone(p1_args)



if __name__ == "__main__":
    unittest.main()
