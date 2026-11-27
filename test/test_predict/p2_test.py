import unittest
from predict import run_predict


class TestP2(unittest.TestCase):
    def test_run_p2(self):
        date_time_str = "20260801"
        p2_args = run_predict.run_p2(
            p1_out_file_dir="/Users/googoogoo/temp/project/backendv2/test_res/123.parquet/p1_wide_20260801.parquet",
            date_time_str=date_time_str,
        )
        self.assertIsNotNone(p2_args)


if __name__ == "__main__":
    unittest.main()
