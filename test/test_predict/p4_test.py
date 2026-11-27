import unittest
from predict.run_predict import run_p4


class TestP4(unittest.TestCase):
    def test_run_p4(self):
        date_time_str = "20260801"
        p4_args = run_p4(
            p3_out_file_dir="/Users/googoogoo/temp/project/backendv2/predict_res/p3_wide_20230101.parquet",
            date_time_str=date_time_str,
        )
        self.assertIsNotNone(p4_args)


if __name__ == "__main__":
    unittest.main()
