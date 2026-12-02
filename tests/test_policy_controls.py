"""POL-D-32 politika kontrolleri testleri (sentetik kod parcaciklari)."""
import textwrap

from services.code_auditor import POLICY_MAP, analyze_file_security_and_quality


def _scan(tmp_path, name, code):
    p = tmp_path / name
    p.write_text(textwrap.dedent(code), encoding='utf-8')
    return analyze_file_security_and_quality(str(p))


def _rules(issues):
    return [(i['rule_id'], i.get('policy_id'), i['severity']) for i in issues]


def test_iam04_default_password(tmp_path):
    out = _scan(tmp_path, 'a.py', '''
        admin_password = "Borusan2026!"
        x = 1
    ''')
    hits = [i for i in out if i['rule_id'] == 'IAM-04']
    assert len(hits) == 2  # degisken kurali + bilinen-metin kurali
    assert all(h['severity'] == 'Kritik' for h in hits)


def test_iam04_clean_patterns(tmp_path):
    out = _scan(tmp_path, 'b.py', '''
        import os
        pwd_hash = generate_password_hash(os.getenv("ADMIN_PASSWORD", ""))
        t = type("password")
    ''')
    assert [i for i in out if i['rule_id'] == 'IAM-04'] == []


def test_inp05_upload_type(tmp_path):
    bad = _scan(tmp_path, 'c.py', '''
        import streamlit as st
        f = st.file_uploader("Yukle")
    ''')
    assert any(i['rule_id'] == 'INP-05' for i in bad)
    good = _scan(tmp_path, 'd.py', '''
        import streamlit as st
        f = st.file_uploader("Yukle", type=["xlsx"])
    ''')
    assert not any(i['rule_id'] == 'INP-05' for i in good)


def test_out05_schema_less_parse(tmp_path):
    bad = _scan(tmp_path, 'e.py', '''
        import json
        d = json.loads(payload)
    ''')
    assert any(i['rule_id'] == 'OUT-05' for i in bad)
    good = _scan(tmp_path, 'f.py', '''
        import json
        d = json.loads('{"a": 1}')
    ''')
    assert not any(i['rule_id'] == 'OUT-05' for i in good)


def test_log02_secret_in_log(tmp_path):
    bad = _scan(tmp_path, 'g.py', '''
        import logging
        logger = logging.getLogger(__name__)
        logger.info(f"login oldu {password}")
    ''')
    hits = [i for i in bad if i['rule_id'] == 'LOG-02']
    assert len(hits) == 1 and hits[0]['severity'] == 'Yüksek'
    good = _scan(tmp_path, 'h.py', '''
        import logging
        logger = logging.getLogger(__name__)
        logger.info("islem tamamlandi: %s", count)
    ''')
    assert not any(i['rule_id'] == 'LOG-02' for i in good)


def test_log03_audit_tamper(tmp_path):
    bad = _scan(tmp_path, 'i.py', '''
        cur.execute("DELETE FROM audit_logs WHERE id = 1")
    ''')
    assert any(i['rule_id'] == 'LOG-03' for i in bad)
    good = _scan(tmp_path, 'j.py', '''
        cur.execute("SELECT * FROM audit_logs WHERE id = ?", (i,))
    ''')
    assert not any(i['rule_id'] == 'LOG-03' for i in good)


def test_ret01_cache_ttl(tmp_path):
    bad = _scan(tmp_path, 'k.py', '''
        import streamlit as st
        @st.cache_data
        def f():
            return 1
    ''')
    assert any(i['rule_id'] == 'RET-01' for i in bad)
    good = _scan(tmp_path, 'l.py', '''
        import streamlit as st
        @st.cache_data(ttl=600)
        def f():
            return 1
    ''')
    assert not any(i['rule_id'] == 'RET-01' for i in good)


def test_agt02_auto_send(tmp_path):
    bad = _scan(tmp_path, 'm.py', '''
        send_email(to, subj, body, auto_send=True)
    ''')
    assert any(i['rule_id'] == 'AGT-02' and i['severity'] == 'Yüksek' for i in bad)
    good = _scan(tmp_path, 'n.py', '''
        send_email(to, subj, body, auto_send=flag)
    ''')
    assert not any(i['rule_id'] == 'AGT-02' for i in good)


def test_policy_mapping_applied(tmp_path):
    out = _scan(tmp_path, 'o.py', '''
        eval(user_input)
    ''')
    sec = [i for i in out if i['rule_id'] == 'SEC-002'][0]
    assert sec['policy_id'] == 'OUT-02'
    assert 'POL-D-32' in sec['policy_ref']
    for rid, (pid, _) in POLICY_MAP.items():
        assert pid is None or isinstance(pid, str)


def test_every_finding_has_policy_id(tmp_path):
    out = _scan(tmp_path, 'p.py', '''
        import streamlit as st
        f = st.file_uploader("Yukle")
        for _, r in df.iterrows():
            pass
    ''')
    assert out, 'bulgu bekleniyordu'
    assert all(i.get('policy_id') for i in out)


def test_excludes_flag(tmp_path):
    import services.code_auditor as CA
    sub = tmp_path / 'tests'
    sub.mkdir()
    p = sub / 'ornek_dosya.py'
    p.write_text('admin_password = "Ornek1234!"\n', encoding='utf-8')
    assert CA.analyze_file_security_and_quality(str(p)) == []
    hits = [i for i in CA.analyze_file_security_and_quality(str(p), apply_excludes=False)
            if i['rule_id'] == 'IAM-04']
    assert len(hits) == 1  # yalnizca degisken kurali (bilinen-metin yok)
