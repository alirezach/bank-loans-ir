from bank_loans_ir import textnorm as t


def test_arabic_letters_and_stray_spaces_are_unified():
    assert t.clean_text("  شركت  فولاد\u200cمباركه ي ") == "شرکت فولاد مبارکه ی"


def test_legal_form_words_do_not_change_the_key():
    assert t.name_key("شرکت فولاد مبارکه اصفهان (سهامی عام)") == t.name_key("فولاد مبارکه اصفهان") == "فولادمبارکهاصفهان"


def test_persian_digits_become_ascii():
    assert t.to_ascii_digits("۱۴۰۵/۰۶/۳۱") == "1405/06/31"
