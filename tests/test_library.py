from wishboard import library


def test_search_batch_passes_concurrency_and_parses_queries(monkeypatch):
    seen = {}

    def fake_invoke(session, code, timeout_ms=0):
        seen["session"] = session
        seen["code"] = code
        seen["timeout"] = timeout_ms
        return {"A": [{"name": "A"}]}

    monkeypatch.setattr(library, "run_invoke", fake_invoke)
    out = library.search_batch([" A ", "A", "", "B"], "sid", limit=3, concurrency=6)
    assert out["A"][0]["name"] == "A"
    assert '"A"' in seen["code"] and '"B"' in seen["code"] and '""' not in seen["code"]
    assert "const CONC = 6;" in seen["code"]
    assert "LIMIT = 3" in seen["code"]
    assert seen["session"] == "sid"
    # 冷启动库列表未就绪时先探测重试，避免 map 直接拿到 0 候选
    assert "getSystemLibraryUuid" in seen["code"]
    assert "await eda.lib_Device.search('Res', SYS)" in seen["code"]
    assert "attempt < 5" in seen["code"]
