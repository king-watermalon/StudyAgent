"""生成实验报告用的两张示意图（系统结构 / 确认门禁流程）。

仅为文档排版服务，不参与运行时逻辑。运行：
    python docs/make_figures.py
输出：docs/figures/architecture.png、docs/figures/gate_flow.png
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT = "C:/Windows/Fonts/msyh.ttc"
FONT_B = "C:/Windows/Fonts/msyhbd.ttc"
OUT = Path(__file__).resolve().parent / "figures"
OUT.mkdir(exist_ok=True)

INK = (27, 31, 36)
MUTED = (107, 114, 128)
BRAND = (47, 111, 235)
BRAND_SOFT = (234, 241, 254)
LINE = (206, 212, 222)
PANEL = (255, 255, 255)
BG = (247, 248, 250)
WARN = (255, 248, 236)
WARN_LINE = (244, 217, 168)


def f(size: int, bold: bool = False):
    return ImageFont.truetype(FONT_B if bold else FONT, size)


def centered(draw, box, text, size=20, bold=False, color=INK, sub=None, sub_size=15):
    x0, y0, x1, y1 = box
    font = f(size, bold)
    lines = text.split("\n")
    heights = [size * 1.45] * len(lines)
    if sub:
        heights.extend([sub_size * 1.5] * len(sub.split("\n")))
    total = sum(heights)
    cy = y0 + ((y1 - y0) - total) / 2
    for line, h in zip(lines, heights):
        w = draw.textlength(line, font=font)
        draw.text((x0 + ((x1 - x0) - w) / 2, cy), line, font=font, fill=color)
        cy += h
    if sub:
        fs = f(sub_size)
        for sub_line in sub.split("\n"):
            w = draw.textlength(sub_line, font=fs)
            draw.text((x0 + ((x1 - x0) - w) / 2, cy), sub_line, font=fs, fill=MUTED)
            cy += sub_size * 1.5


def box(draw, xy, text, size=20, bold=False, fill=PANEL, outline=LINE, sub=None, radius=12):
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=2)
    centered(draw, xy, text, size, bold, INK, sub)


def arrow(draw, p1, p2, color=LINE, width=3, head=10):
    draw.line([p1, p2], fill=color, width=width)
    import math

    ang = math.atan2(p2[1] - p1[1], p2[0] - p1[0])
    left = (p2[0] - head * math.cos(ang - math.pi / 7), p2[1] - head * math.sin(ang - math.pi / 7))
    right = (p2[0] - head * math.cos(ang + math.pi / 7), p2[1] - head * math.sin(ang + math.pi / 7))
    draw.polygon([p2, left, right], fill=color)


def label(draw, pos, text, size=15, color=MUTED):
    draw.text(pos, text, font=f(size), fill=color)


def figure_architecture():
    W, H = 1720, 620
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((60, 40), "图 1  StudyAgent 系统结构与执行链路", font=f(28, True), fill=INK)
    d.text((60, 86), "聊天界面 → Agent 循环（LLM 选择工具）→ 工具注册表/参数校验 → 业务函数 → SQLite → 结果回填 LLM",
           font=f(17), fill=MUTED)

    y = 200
    h = 110
    ui = (70, y, 280, y + h)
    ag = (350, y, 640, y + h)
    reg = (710, y, 1000, y + h)
    biz = (1070, y, 1330, y + h)
    dbx = (1400, y, 1650, y + h)

    box(d, ui, "聊天界面", 21, True, BRAND_SOFT, BRAND, sub="Web(Flask) / CLI")
    box(d, ag, "Agent 循环", 21, True, sub="LLM 决定工具与参数\n最多 12 步")
    box(d, reg, "工具注册表", 21, True, sub="JSON Schema + 参数校验")
    box(d, biz, "业务函数", 21, True, sub="3 项工具的真实实现")
    box(d, dbx, "SQLite", 21, True, sub="assignments / tasks")

    for a, b in [(ui, ag), (ag, reg), (reg, biz), (biz, dbx)]:
        arrow(d, (a[2] + 6, y + h // 2), (b[0] - 8, y + h // 2), BRAND if a is ui else LINE, 3)

    # 回送链
    ret_y = y + h + 70
    arrow(d, (dbx[0] + 60, dbx[3] + 6), (dbx[0] + 60, ret_y), LINE)
    d.line([(dbx[0] + 60, ret_y), (ag[0] + 60, ret_y)], fill=LINE, width=3)
    arrow(d, (ag[0] + 60, ret_y), (ag[0] + 60, ag[3] + 8), LINE)
    label(d, (700, ret_y - 28), "工具结果以 JSON 回填对话历史，由模型组织成自然语言答复")

    # 旁路组件
    trace = (350, 420, 640, 500)
    gate = (710, 420, 1000, 500)
    box(d, trace, "执行轨迹 Trace", 18, True, fill=PANEL, sub="JSONL：请求/调用/结果/门禁")
    box(d, gate, "确认门禁", 18, True, fill=WARN, outline=WARN_LINE, sub="运行时持有授权，模型不可自授权")
    d.line([(ag[0] + 145, ag[3] + 4), (ag[0] + 145, 418)], fill=LINE, width=2)
    d.line([(reg[0] + 145, reg[3] + 4), (reg[0] + 145, 418)], fill=WARN_LINE, width=2)

    img.save(OUT / "architecture.png", quality=95)
    return OUT / "architecture.png"


def figure_gate():
    W, H = 1720, 700
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((60, 36), "图 2  create_task 的确认门禁与写入路径", font=f(28, True), fill=INK)
    d.text((60, 82), "校验 → 去重 → 门禁 → 故障 → 写入的固定顺序；授权只能来自用户明确确认，且一次授权只放行一次写入",
           font=f(17), fill=MUTED)

    y = 180
    h = 96
    w = 210
    xs = [70, 350, 630, 950, 1260]
    nodes = [
        ("创建请求", "模型调用 create_task"),
        ("参数校验", "必填 / 日期格式 / 长度"),
        ("去重检查", "同课程+同截止日+同名"),
        ("已获用户授权？", "grants > 0"),
        ("写入 SQLite", "返回真实 task_id"),
    ]
    boxes = []
    for x, (t, s) in zip(xs, nodes):
        b = (x, y, x + w, y + h)
        boxes.append(b)
        hot = t == "已获用户授权？"
        box(d, b, t, 19, True, WARN if hot else PANEL, WARN_LINE if hot else LINE, sub=s)

    for a, b in zip(boxes, boxes[1:]):
        arrow(d, (a[2] + 6, y + h // 2), (b[0] - 8, y + h // 2), LINE)
    label(d, (boxes[3][2] + 8, y + h // 2 - 26), "是")

    # 失败分支：校验失败 / 重复
    fb = (300, 350, 860, 442)
    box(d, fb, "拒绝并返回结构化错误", 18, True, fill=PANEL,
        sub="invalid_argument / duplicate / write_failed，均不写库")
    for x in (455, 735):
        d.line([(x, y + h + 4), (x, 348)], fill=LINE, width=2)
        arrow(d, (x, 348), (x, 352), LINE)
    label(d, (300, 306), "校验失败 / 重复 / 写入故障")

    # 未授权分支
    nb = (950, 350, 1160, 442)
    box(d, nb, "登记 pending 动作", 18, True, fill=PANEL, sub="返回 confirmation_required\n不写库")
    d.line([(1055, y + h + 4), (1055, 348)], fill=WARN_LINE, width=3)
    arrow(d, (1055, 348), (1055, 352), WARN_LINE)
    label(d, (1040, 310), "否", 16, (161, 98, 7))

    # 用户确认
    cb = (950, 500, 1160, 592)
    box(d, cb, "用户明确确认", 18, True, fill=BRAND_SOFT, outline=BRAND,
        sub="运行时正则判定\n+ 上轮询问白名单")
    arrow(d, (1055, nb[3] + 4), (1055, 498), LINE)

    # 回环：从确认框底部下行 → 左移 → 上行 → 进入“已获授权？”底部
    loop_x = 900
    d.line([(1055, cb[3] + 4), (1055, 640)], fill=BRAND, width=3)
    d.line([(1055, 640), (loop_x, 640)], fill=BRAND, width=3)
    d.line([(loop_x, 640), (loop_x, 320)], fill=BRAND, width=3)
    d.line([(loop_x, 320), (1005, 320)], fill=BRAND, width=3)
    arrow(d, (1005, 320), (1005, y + h + 6), BRAND)
    label(d, (620, 588), "grant +1（一次授权仅放行一次写入）", 15, BRAND)

    img.save(OUT / "gate_flow.png", quality=95)
    return OUT / "gate_flow.png"


if __name__ == "__main__":
    print(figure_architecture())
    print(figure_gate())
