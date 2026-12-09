from bank_loans_ir import ids

VALID_LEGAL = ["10101862318", "10103500247", "10101335408", "14004678946", "10260289464"]


def test_legal_checksum():
    assert all(ids.legal_checksum_ok(c) for c in VALID_LEGAL)
    assert not ids.legal_checksum_ok("10101862319")


def test_natural_checksum():
    assert ids.natural_checksum_ok("1234567891")  # the usual made-up test code
    assert not ids.natural_checksum_ok("1234567890")


def test_messy_cells_are_read():
    for raw in ("10101862318", "۱۰۱۰۱۸۶۲۳۱۸", 10101862318.0, " 1010186231 8"):
        n = ids.parse_nid(raw)
        assert (n.value, n.kind, n.checksum_ok) == ("10101862318", ids.LEGAL, True)


def test_nothing_is_invented():
    assert not ids.parse_nid("123") and ids.parse_nid("123").note == "bad_length_3"
    assert not ids.parse_nid("0") and not ids.parse_nid(None)
    bad = ids.parse_nid("10101862319")
    assert bad.value == "10101862319" and bad.checksum_ok is False  # kept as written, and flagged
