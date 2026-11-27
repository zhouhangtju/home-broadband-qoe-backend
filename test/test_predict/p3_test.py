import unittest
from predict.run_predict import run_p3
from predict.p3_predict import Step3PredictArgs


class TestP3Predict(unittest.TestCase):
    def test_p3_predict(self):
        p2_out_file_dir = (
            "/Users/googoogoo/temp/project/backendv2/test/p2_wide_20260801.parquet"
        )
        date_time_str = "20230101"
        p3_out_file_dir = run_p3(p2_out_file_dir, date_time_str)
        self.assertIsNotNone(p3_out_file_dir)


if __name__ == "__main__":
    unittest.main()
