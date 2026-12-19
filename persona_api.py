from flask import Blueprint, jsonify, request
import memory as mem
from dialogue import Turn
import personality as profiles
from database import db, setting, set_value
from provider import stream_text, has_key

persona_api = Blueprint("personas", __name__, url_prefix="/api/personas")


@persona_api.get("")
def listing():
    active = int(setting("active_persona"))
    p = profiles.get_persona(request.args.get("id", type=int) or active)
    pid = p["persona"]
    choices = [
        profiles.get_persona(row[0])
        for row in db().execute("SELECT id FROM personas ORDER BY id")
    ]
    versions = [
        dict(r)
        for r in db().execute(
            "SELECT revision,stamp,note FROM persona_versions WHERE persona=? ORDER BY revision DESC",
            (pid,),
        )
    ]
    return jsonify(
        active=active,
        selected=p,
        choices=[{"id": x["persona"], "name": x["config"]["name"]} for x in choices],
        versions=versions,
        bonds=profiles.bonds(pid),
        defaults=profiles.DEFAULT,
        kinds=profiles.BOND_KINDS,
    )


@persona_api.post("")
def change():
    data = request.get_json()
    if not isinstance(data, dict):
        raise ValueError("请求格式无效")
    action = data.get("action")
    pid = data.get("id")
    with db():
        db().execute("BEGIN IMMEDIATE")
        if action == "create":
            pid = profiles.write_version(None, data.get("config"), "创建人格")
        else:
            if type(pid) != int or pid < 1:
                raise ValueError("请选择人格")
            p = profiles.get_persona(pid)
            if p["revision"] != data.get("revision"):
                return jsonify(error="该人格已在其他窗口更新，请刷新后再试"), 409
            if action == "save":
                profiles.write_version(pid, data.get("config"), "保存修改")
            elif action == "activate":
                set_value("active_persona", str(pid))
                set_value("persona", p["config"]["custom"])
            elif action == "restore":
                version = data.get("target")
                if type(version) != int or version < 1:
                    raise ValueError("版本无效")
                previous = profiles.get_persona(pid, version)
                profiles.write_version(pid, previous["config"], f"恢复自 v{version}")
            elif action == "remember":
                kind = data.get("kind")
                body = str(data.get("body", "")).strip()
                if kind not in profiles.BOND_KINDS or not 1 <= len(body) <= 500:
                    raise ValueError("请选择类型，并填写 1 到 500 字")
                if not profiles.allowed(body):
                    raise ValueError("内容匹配禁记词")
                db().execute(
                    "INSERT OR IGNORE INTO bonds(persona,kind,body,stamp) VALUES(?,?,?,?)",
                    (pid, kind, body, mem.now()),
                )
            elif action == "forget":
                db().execute(
                    "DELETE FROM bonds WHERE persona=? AND id=?",
                    (pid, data.get("bond")),
                )
            else:
                raise ValueError("操作无效")
    return jsonify(id=pid)


@persona_api.post("/preview")
def preview():
    data = request.get_json()
    if not isinstance(data, dict):
        raise ValueError("请求格式无效")
    question = str(data.get("question", "")).strip()
    if len(question) > 2000:
        raise ValueError("预览问题最长 2000 字")
    test = data.get("test") is True
    if data.get("id") is not None and type(data["id"]) != int:
        raise ValueError("人格无效")
    if data.get("active"):
        p = profiles.get_persona()
    elif data.get("target"):
        if type(data["target"]) != int:
            raise ValueError("版本无效")
        p = profiles.get_persona(data.get("id"), data["target"])
    else:
        p = {"config": profiles.validate(data.get("config")), "persona": data.get("id")}
    personal = not test and bool(p["persona"]) and profiles.allowed(question)
    matches = Turn(question).records() if personal and question else []
    parts = profiles.layers(
        p["config"],
        p["persona"],
        matches,
        personal,
        "独立试聊" if test else "网页",
        question,
    )
    prompt = profiles.compose(parts)
    answer = ""
    if test:
        if not has_key():
            raise ValueError("试聊需要开启 DeepSeek")
        if not question:
            raise ValueError("请输入试聊问题")
        recent = data.get("recent", [])
        if not isinstance(recent, list) or not all(
            isinstance(pair, list)
            and len(pair) == 2
            and all(isinstance(v, str) and len(v) <= 4000 for v in pair)
            for pair in recent
        ):
            raise ValueError("试聊记录无效")
        answer = "".join(
            stream_text(
                {"question": question, "recent": recent[-4:], "records": []},
                trial_prompt=prompt,
            )
        )
    return jsonify(layers=parts, prompt=prompt, answer=answer)
