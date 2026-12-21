

def test_clean_log_removes_names_and_ids_everywhere():
    from cardwright.redact import clean_log
    acct = "ABCDEFGHIJKLMNOPQRSTUVWX12"
    text = (f'{{"userId":"{acct}", "playerName":"Some Player#12345", "grpId": 70031}}\n'
            f'{{"{acct}": [1]}} Some Player joined; C:\\Users\\Winuser\\x\n'
            '{"sessionId":"s3ss10nvalue", "x":"s3ss10nvalue", "CollationId": 100055}')
    out = clean_log(text, ("Winuser",))
    for secret in (acct, "Some Player", "12345", "Winuser", "s3ss10nvalue"):
        assert secret not in out
    assert '"grpId": 70031' in out and '"CollationId": 100055' in out
