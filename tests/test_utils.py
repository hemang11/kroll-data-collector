from kroll_crawler.utils import safe_filename


def test_safe_filename_basic():
    assert safe_filename("Hello World") == "Hello_World"


def test_safe_filename_symbols():
    assert safe_filename("A/B:C") == "A_B_C"
