"""Local, credential-free v0.3 browser acceptance using Microsoft Edge."""

import os, sys, threading, tempfile, logging
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(MYAI_DATA=tmp, MYAI_ENV="test")
    Path(tmp, "web.key").write_text("test")
    from app import app

    logging.getLogger("werkzeug").disabled = True
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1360, "height": 900})
        page.set_default_timeout(5000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on(
            "console",
            lambda msg: print(msg.text[:120]) if msg.type == "error" else None,
        )
        page.goto(f"http://127.0.0.1:{server.server_port}/#key=test")
        page.wait_for_selector("#greeting")
        expect(page).to_have_title("Tokosaki · 常咲")
        expect(page.locator(".brand")).to_have_text("Tokosaki 常咲")
        assert page.locator(".brand").evaluate("e => e.scrollWidth <= e.clientWidth")
        if "--preview" in sys.argv:
            page.screenshot(path="private/desktop.png")

        def nav(name):
            page.click(f'#navigation [data-tab="{name}"]')
            page.wait_for_selector(
                "#" + ({"profile": "memory", "reports": "memory"}.get(name, name))
            )

        def send(note):
            page.fill("#msg", note)
            page.click("#send")
            page.wait_for_selector("#stop", state="hidden")

        page.fill("#msg", "/")
        expect(page.locator("#commandMenu")).to_be_visible()
        page.fill("#msg", "/rem")
        page.press("#msg", "Tab")
        expect(page.locator("#msg")).to_have_value("/记住 ")
        page.fill("#msg", "／日")
        page.press("#msg", "ArrowDown")
        page.press("#msg", "Enter")
        expect(page.locator("#msg")).to_have_value("/日程 ")
        page.fill("#msg", "/")
        page.press("#msg", "Escape")
        expect(page.locator("#commandMenu")).to_be_hidden()
        page.set_viewport_size({"width": 390, "height": 844})
        page.fill("#msg", "/帮")
        page.locator("#commandMenu button").first.click()
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
        page.press("#msg", "Enter")
        expect(page.locator("#messages")).to_contain_text("可用指令")
        page.wait_for_selector("#stop", state="hidden")
        assert page.locator("#sessions button").count() == 0
        page.set_viewport_size({"width": 1360, "height": 900})
        page.click("#newChat")
        page.wait_for_selector("#messages h2")
        send("第一条问题")
        assert "0 轮上下文" in page.inner_text("#messages"), page.inner_text(
            "#messages"
        )
        send("接着说")
        assert "1 轮上下文" in page.inner_text("#messages"), page.inner_text(
            "#messages"
        )
        page.get_by_text("重新生成", exact=True).click()
        page.wait_for_selector("#stop", state="hidden")
        assert page.locator(".answer").count() == 2
        page.click("#newChat")
        page.wait_for_selector("#messages h2")
        send("新的话题")
        assert "0 轮上下文" in page.inner_text("#messages")
        page.fill("#msg", "应该停止")
        page.click("#send")
        page.click("#stop")
        page.wait_for_selector("#stop", state="hidden")
        assert "已停止" in page.inner_text("#messages")
        page.reload()
        page.wait_for_selector("#sessions button")
        assert page.locator("#sessions button").count() == 2
        page.locator("#sessions button").first.click()
        page.wait_for_selector(".answer")
        assert "应该停止" not in page.inner_text("#messages")
        nav("library")
        page.set_input_files(
            "#upload",
            {
                "name": "memo.txt",
                "mimeType": "text/plain",
                "buffer": "通知资料".encode(),
            },
        )
        page.wait_for_selector("#sources .card")
        page.wait_for_selector("#detail[open]")
        assert "通知资料" in page.inner_text("#original")
        page.click("#close")
        nav("goals")
        page.click("#addGoal")
        page.fill("[name=title]", "读完三本书")
        page.fill("[name=tags]", "阅读")
        page.click("#entries button")
        page.wait_for_selector("#goalList .card")
        nav("plan")
        page.click("#addEvent")
        page.fill("[name=title]", "读书会")
        page.fill("[name=day]", "2099-03-01")
        page.fill("[name=from]", "09:00")
        page.fill("[name=to]", "10:00")
        page.click("#entries button")
        page.wait_for_selector("#detail", state="hidden")
        nav("home")
        page.get_by_text("规划今天", exact=True).click()
        page.fill("#planDate", "2099-03-01")
        page.click("#generatePlan")
        expect(page.locator("#planBasis")).to_contain_text("10:00 – 12:00")
        expect(page.locator("#agenda .card")).to_have_count(1)
        page.click("#cancelPlan")
        expect(page.locator("#agenda .card")).to_have_count(1)
        page.click("#openPlan")
        page.click("#generatePlan")
        page.wait_for_selector(".planItem")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
        if "--preview" in sys.argv:
            page.locator("#planner").screenshot(path="private/plan-mobile.png")
        page.fill(".planItem input[aria-label]", "读第一章")
        page.locator(".planItem input[type=time]").first.fill("09:30")
        page.click(".planItem .primary")
        expect(page.locator(".planItem span")).to_contain_text("冲突")
        page.locator(".planItem input[type=time]").first.fill("10:05")
        page.click(".planItem .primary")
        expect(page.locator("#agenda")).to_contain_text("10:05–10:45 读第一章")
        page.click("#cancelPlan")
        page.set_viewport_size({"width": 1360, "height": 900})
        page.reload()
        page.wait_for_selector("#sessions button")
        nav("plan")
        page.select_option("#period", "all")
        expect(page.locator("#agenda")).to_contain_text("10:05–10:45 读第一章")
        page.get_by_text("2099-03-01 · 10:05–10:45 读第一章", exact=False).click()
        expect(page.locator("[name=from]")).to_have_value("10:05")
        page.click("#close")
        nav("library")

        def notice(name, text):
            page.set_input_files(
                "#upload",
                {"name": name, "mimeType": "text/plain", "buffer": text.encode()},
            )
            expect(page.locator("#sourceName")).to_contain_text(name)
            page.wait_for_selector("#detail[open]")

        notice("旧通知.txt", "青禾读书会报名截止日期为2099年3月5日。")
        expect(page.get_by_text("确认采用", exact=True)).to_have_count(0)
        expect(page.locator("#entries [name=state]")).to_have_value("已确认")
        page.click("#close")
        notice(
            "新通知.txt",
            "📌 补充通知。\n青禾读书会报名截止日期由2099年3月5日调整至2099年3月12日。",
        )
        page.set_viewport_size({"width": 390, "height": 844})
        candidate = page.locator(".candidate")
        expect(candidate).to_contain_text("日期冲突")
        expect(candidate).to_contain_text("2099-03-05")
        conflict_form = page.locator("form.edit").filter(has=candidate)
        expect(conflict_form.locator("[name=day]")).to_have_value("2099-03-12")
        conflict_form.get_by_text("定位原文", exact=True).click()
        expect(page.locator("#original mark")).to_contain_text("调整至2099年3月12日")
        candidate.locator("button").click()
        expect(candidate.locator("pre")).to_contain_text("2099年3月5日")
        assert page.locator("#detail").evaluate("d=>d.scrollWidth<=d.clientWidth")
        if "--preview" in sys.argv:
            page.locator(".reviewBox").filter(has=candidate).screenshot(
                path="private/review-mobile.png"
            )
        conflict_form.get_by_text("确认采用", exact=True).click()
        expect(conflict_form.locator(".reviewBox span")).to_contain_text("请先选择")
        candidate.locator("select").select_option("replace")
        conflict_form.get_by_text("确认采用", exact=True).click()
        expect(page.locator(".candidate")).to_have_count(0)
        expect(page.locator("#entries [name=state]").first).to_have_value("已确认")
        page.click("#close")
        page.set_viewport_size({"width": 1360, "height": 900})
        nav("home")
        page.click("#addTask")
        page.fill("[name=title]", "复盘测试任务")
        page.fill("[name=day]", "2020-01-02")
        page.click("#entries button")
        page.wait_for_selector("#detail", state="hidden")
        expect(page.locator("#pending")).to_contain_text("复盘与调整")
        page.click("#pending")
        item = page.locator(".reviewItem").filter(has_text="复盘测试任务")
        expect(item).to_contain_text("已错过")
        item.get_by_text("核对记忆", exact=False).click()
        expect(page.locator("#entries [name=title]")).to_have_value("复盘测试任务")
        page.fill("#entries [name=tags]", "复盘纠错")
        with page.expect_response(lambda r: "/api/source/" in r.url) as corrected:
            page.locator("#entries button[type=submit]").click()
        assert corrected.value.ok
        expect(page.locator("#entries [name=tags]")).to_have_value("复盘纠错")
        expect(page.locator("#status")).not_to_have_text("处理中…")
        page.click("#close")
        item.get_by_text("顺延或拆分").click()
        page.fill("#adjustDialog input[type=date]", "2099-03-01")
        page.click("#adjustDialog .adjustMain > button")
        expect(page.locator(".adjustSlot input[type=time]").first).to_have_value(
            "10:45"
        )
        page.get_by_text("取消", exact=True).click()
        expect(item).to_contain_text("2020-01-02")
        item.get_by_text("顺延或拆分").click()
        page.set_viewport_size({"width": 390, "height": 844})
        page.fill("#adjustDialog input[type=date]", "2099-03-01")
        page.select_option("#adjustDialog select", "拆分")
        page.get_by_text("查找可用时段", exact=True).click()
        expect(page.locator(".adjustSlot")).to_have_count(2)
        assert page.locator("#adjustDialog").evaluate("d=>d.scrollWidth<=d.clientWidth")
        if "--preview" in sys.argv:
            page.locator("#adjustDialog").screenshot(
                path="private/reschedule-mobile.png"
            )
        page.get_by_text("确认调整", exact=True).click()
        history = page.locator(".historyRow")
        expect(history).to_contain_text("（2/2）")
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
        page.once("dialog", lambda d: d.accept())
        page.get_by_text("撤回调整", exact=True).click()
        expect(item).to_contain_text("2020-01-02")
        item.get_by_text("登记完成").click()
        page.get_by_text("确认完成", exact=True).click()
        expect(item).to_contain_text("逾期完成")
        item.get_by_text("纠正完成时间").click()
        page.fill("#adjustDialog input", "2020-01-02T12:00")
        page.get_by_text("确认完成", exact=True).click()
        expect(page.locator(".historyRow").first).to_contain_text("2020-01-02 12:00")
        page.set_viewport_size({"width": 1360, "height": 900})
        for name in ["profile", "reports", "memory", "personality", "settings", "home"]:
            nav(name)
        nav("personality")
        page.wait_for_selector("#person-name")
        expect(page.locator("#person-name")).to_have_value("Tokosaki")
        page.click("#newPersona")
        page.fill("#person-name", "青禾")
        page.fill("#person-address", "小林")
        page.select_option("#person-receipt_tone", "温柔")
        page.click("#savePersona")
        page.wait_for_selector("#activate")
        page.click("#activate")
        expect(page.locator("#revision")).to_contain_text("使用中")
        page.click('[data-pane="bonds"]')
        page.fill("#bondBody", "我们约好一起读书")
        page.click("#bondForm button")
        page.wait_for_selector("#bondList article")
        page.click('[data-pane="trial"]')
        page.fill("#sample", "晚上好")
        page.click("#testPersona")
        page.wait_for_selector("#trialLog article")
        assert "一起读书" not in page.text_content("#layers")
        page.click("#previewActive")
        expect(page.locator("#layers")).to_contain_text("一起读书")
        page.click('[data-pane="identity"]')
        page.fill("#person-name", "小青")
        page.click("#savePersona")
        expect(page.locator("#revision")).to_contain_text("v2")
        page.click('[data-pane="versions"]')
        page.once("dialog", lambda d: d.accept())
        page.get_by_text("恢复", exact=True).click()
        expect(page.locator("#revision")).to_contain_text("v3")
        assert page.input_value("#person-name") == "青禾"
        assert page.input_value("#person-receipt_tone") == "温柔"
        if "--preview" in sys.argv:
            page.screenshot(path="private/persona-desktop.png", full_page=True)
        page.click("#theme")
        assert page.locator("html.dark").count() == 1
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(250)
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
        if "--preview" in sys.argv:
            page.screenshot(path="private/persona-mobile.png", full_page=True)
        page.click('#mobile [data-tab="home"]')
        page.wait_for_selector("#home")
        if "--preview" in sys.argv:
            page.screenshot(path="private/mobile.png", full_page=True)
        for name in ["chat", "plan", "memory", "home"]:
            page.click(f'#mobile [data-tab="{name}"]')
            page.wait_for_selector("#" + name)
            assert page.evaluate("document.body.scrollWidth<=innerWidth"), name
        page.click('#mobile [data-tab="chat"]')
        page.select_option("#mode", "auto")
        send("下周五之前我要完成一份课程论文，大概需要6个小时。")
        expect(page.locator(".answer").last).to_contain_text("360 分钟")
        expect(page.locator("#messages")).to_contain_text("确认加入日历")
        send("周二没空，换个时间")
        expect(page.locator(".answer").last).to_contain_text("周三")
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
        if "--preview" in sys.argv:
            page.screenshot(path="private/schedule-mobile.png")
        page.get_by_text("确认加入日历", exact=True).click()
        expect(page.locator(".answer").last).to_contain_text("已加入日历")
        expect(page.locator("#stop")).to_be_hidden()
        page.set_viewport_size({"width": 1360, "height": 900})
        nav("plan")
        page.select_option("#period", "all")
        expect(page.locator("#agenda .card").filter(has_text="课程论文")).to_have_count(
            4
        )
        nav("chat")
        page.get_by_text("撤回排程", exact=True).click()
        expect(page.locator(".answer").last).to_contain_text("已撤回")
        expect(page.locator("#stop")).to_be_hidden()
        nav("plan")
        expect(page.locator("#agenda .card").filter(has_text="课程论文")).to_have_count(
            0
        )
        nav("settings")
        expect(page.locator("#balanceValue")).to_contain_text("12.30 元")
        with page.expect_response(lambda r: "/api/balance" in r.url):
            page.click("#refreshBalance")
        expect(page.locator("#balanceValue")).to_contain_text("赠金 2.30 元")
        page.get_by_text("消息与网关诊断", exact=True).click()
        expect(page.locator("#traceList details").first).to_be_visible()
        page.locator("#traceList summary").first.click()
        expect(page.locator("#traceList details").first).to_contain_text("追踪编号")
        expect(page.locator("#schedule_mode")).to_have_value("semi")
        page.select_option("#schedule_mode", "manual")
        with page.expect_response(lambda r: "/api/settings" in r.url):
            page.click("#preferences button")
        page.reload()
        page.wait_for_selector("#greeting")
        nav("settings")
        expect(page.locator("#schedule_mode")).to_have_value("manual")
        nav("home")
        page.select_option("#mode", "ask")
        send("我喜欢晚上散步")
        page.click("#newChat")
        send("我喜欢晚上散步")
        nav("memory")
        page.click("#insightJump")
        expect(page.locator(".proposal")).to_contain_text("2 个不同会话")
        page.set_viewport_size({"width": 390, "height": 844})
        page.click(".proposal summary")
        expect(page.locator(".proposal details button")).to_have_count(2)
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
        if "--preview" in sys.argv:
            page.screenshot(path="private/cognition-mobile.png")
        page.fill(".proposal input", "我喜欢晚上在公园散步")
        page.get_by_text("确认记住", exact=True).click()
        expect(page.locator(".cognition")).to_contain_text("我喜欢晚上在公园散步")
        page.get_by_text("记忆分层", exact=True).click()
        ranked = page.locator(".memoryRank").filter(has_text="我喜欢晚上在公园散步")
        expect(ranked).to_contain_text("已确认的观察")
        with page.expect_response(lambda r: "/api/cognition/priority" in r.url):
            ranked.locator("select").select_option("1")
        expect(ranked.locator("select")).to_have_value("1")
        page.get_by_text("关联与变化", exact=True).click()
        expect(page.locator(".cognition")).to_contain_text("同一属性的变化")
        page.get_by_text("会话摘要", exact=True).click()
        expect(page.locator(".cognition")).to_contain_text("我喜欢晚上散步")
        page.select_option("#view", label="全部记忆")
        page.click("#auditJump")
        page.fill(".audit input", "手动调级")
        page.click(".audit form button")
        item = page.locator(".audit details").filter(has_text="手动调级").first
        item.locator("summary").click()
        expect(item).to_contain_text("自动 → 一般")
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
        page.once("dialog", lambda dialog: dialog.accept())
        item.get_by_text("撤销本次操作", exact=True).click()
        expect(page.locator(".audit")).to_contain_text("一般 → 自动")
        expect(page.locator(".audit")).to_contain_text("已撤销")
        page.set_viewport_size({"width": 1360, "height": 900})
        expect(page.locator(".audit h2")).to_have_text("行为审计")
        page.select_option("#view", label="自身认知")
        expect(page.locator(".knowledge").first).to_contain_text("能力总览")
        commands = page.locator(".knowledge").filter(has_text="指令速查 · 网页")
        commands.locator("summary").click()
        expect(commands.locator("p")).to_contain_text("/确认撤销")
        # The memory list must remain navigable beyond the first page.
        from database import connect
        from contextlib import closing

        with closing(connect()) as conn, conn:
            sid = conn.execute(
                "INSERT INTO sources(name,body,channel) VALUES('分页测试','测试资料','网页')"
            ).lastrowid
            conn.executemany(
                """INSERT INTO records(source,kind,title,day,state,created,updated)
                VALUES(?,'笔记',?,'','已确认','2026-12-18','2026-12-18')""",
                [(sid, f"分页样本{i:03}") for i in range(81)],
            )
        page.select_option("#view", label="全部记忆")
        expect(page.locator("#results .card")).to_have_count(80)
        expect(page.locator("#results")).not_to_contain_text("分页样本000")
        page.get_by_text("加载更多记忆", exact=True).click()
        expect(page.locator("#results")).to_contain_text("分页样本000")
        assert not errors, errors
        browser.close()
    server.shutdown()
print(
    "PASS desktop and mobile navigation, chat, stop, retry, history, upload, calendar, goals and theme"
)
