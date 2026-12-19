"""Run against an isolated temporary store; optional live DeepSeek extraction/query."""

import argparse
import io
import os
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
parser.add_argument(
    "--live",
    action="store_true",
    help="Use TOKOSAKI_TEST_API_KEY for paid DeepSeek requests",
)
live = parser.parse_args().live
if live:
    test_key = os.environ.get("TOKOSAKI_TEST_API_KEY", "").strip()
    if not test_key:
        parser.error("--live requires TOKOSAKI_TEST_API_KEY")

with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(MYAI_DATA=tmp, MYAI_ENV="test")
    import assistant_service as module
    from app import app

    for name in ("web", "bridge"):
        Path(tmp, name + ".key").write_text(name)

    def fake(instruction, payload, image=None):
        if "records:[" in instruction:
            return {
                "records": [{"title": "培训报名", "kind": "任务", "day": "2026-12-21"}]
            }
        if "save:false" in instruction:
            return {"save": False}
        return {"answer": "2026-12-22 来源 #1"}

    with ExitStack() as stack:
        if live:
            # Keep the isolated test store and enable only the provider transport.
            import provider

            stack.enter_context(patch.dict(os.environ, DEEPSEEK_API_KEY=test_key))
            stack.enter_context(patch.object(provider, "MOCK", False))
        else:
            stack.enter_context(patch.object(module, "model", fake))

        c = app.test_client()
        w = {"Authorization": "Bearer web"}
        q = {"Authorization": "Bearer bridge"}

        def qq(uid, mid, text):
            return c.post(
                "/internal/qq", headers=q, json={"uid": uid, "id": mid, "text": text}
            ).get_json()["reply"]

        assert c.get("/api/data").status_code == 403
        assert c.get("/api/data", headers=q).status_code == 403
        assert qq("other", "a", "我的计划") == ""
        command = c.post("/api/pair", headers=w).get_json()["reply"]
        assert "已绑定" in qq("me", "b", command)
        assert qq("other", "c", command) == ""

        def upload():
            r = c.post(
                "/api/upload",
                headers=w,
                data={
                    "file": (
                        io.BytesIO("培训报名截止日期为2026年12月21日。".encode()),
                        "training.txt",
                    )
                },
            )
            assert r.status_code == 200, r.get_json()

        upload()
        upload()
        records = c.get("/api/data", headers=w).get_json()["records"]
        assert len(records) == 1
        rec = records[0]
        rec["day"] = "2026-12-22"
        url = f"/api/record/{rec['id']}"
        assert c.post(url, json=rec, headers=w).status_code == 200
        assert c.post(url, json=rec, headers=w).status_code == 409
        answer = qq("me", "d", "培训报名是哪天？请用 YYYY-MM-DD 并标明来源号")
        assert "2026-12-22" in answer and "#1" in answer, answer
        assert qq("me", "d", "重复") == answer
        if not live:
            with patch.object(module, "has_key", return_value=True), patch.object(
                module,
                "model",
                return_value={
                    "answer": "培训报名（来源 #1），记录 #2。",
                    "sources": [1, 999],
                },
            ):
                assert qq("me", "ref1", "培训报名是哪天？") == "培训报名，记录 #2。"
            assert qq("other", "ref2", "来源 #1") == ""
            for query in ("出处是什么？", "你是怎么知道的？", "来源 #1"):
                detail = qq("me", query, query)
                assert (
                    "training.txt" in detail
                    and "培训报名" in detail
                    and "#999" not in detail
                )
            qq("me", "private", "这次不要记录 培训报名")
            assert "没有可追溯" in qq("me", "ref3", "出处")
        qq("me", "e", "完成 1")
        assert (
            c.get("/api/data", headers=w).get_json()["records"][0]["state"] == "已完成"
        )
        assert c.get("/api/source/1?file=1", headers=w).data.decode().startswith("培训")
print(
    "PASS isolated upload, deduplication, revision, binding, cross-channel query and completion"
)
