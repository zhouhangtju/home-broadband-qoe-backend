import unittest


class TestUtils(unittest.TestCase):
    def test_find_data_file(self):
        from predict.utils import find_data_file, DATA_FORMAT

        date_time_str = "20260801"
        data_file = find_data_file(date_time_str)
        print(data_file)





if __name__ == "__main__":
    unittest.main()