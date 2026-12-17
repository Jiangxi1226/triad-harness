"""三个办公任务的确定性执行脚本（由 agent 通过终端运行）。"""

CLEAN_SALES = r'''
import datetime as dt
from openpyxl import load_workbook, Workbook
from openpyxl.chart import LineChart, PieChart, BarChart, Reference

src = load_workbook("sales_dirty.xlsx")
ws = src["销售明细"]
raw = [[c.value for c in r] for r in ws.iter_rows(min_row=3)]

def parse(v):
    if isinstance(v, dt.datetime):
        return v
    if isinstance(v, str):
        s = v.strip()
        for f in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
            try:
                return dt.datetime.strptime(s, f)
            except ValueError:
                pass
    return None

seen, clean = set(), []
for r in raw:
    if not any(r):
        continue
    d = parse(r[1])
    if d is None or r[4] is None or r[5] is None:
        continue
    key = (r[0], d, r[2], r[3], float(r[4]), int(r[5]))
    if key in seen:
        continue
    seen.add(key)
    clean.append(key)

out = load_workbook("sales_dirty.xlsx")
cw = out.create_sheet("清洗后")
cw.append(["订单ID", "日期", "客户", "区域", "金额", "数量"])
for row in clean:
    cw.append(list(row))
for row in cw.iter_rows(min_row=2, max_col=2):
    row[1].number_format = "yyyy-mm-dd"

sumw = out.create_sheet("汇总")
sumw.append(["月份", "销售额"])
months = {}
for r in clean:
    k = r[1].strftime("%Y-%m")
    months[k] = months.get(k, 0) + r[4]
for k in sorted(months):
    sumw.append([k, months[k]])
line = LineChart()
line.title = "月度趋势"
line.add_data(Reference(sumw, min_col=2, min_row=1, max_row=sumw.max_row), titles_from_data=True)
line.set_categories(Reference(sumw, min_col=1, min_row=2, max_row=sumw.max_row))
cw.add_chart(line, "H2")

reg = {}
for r in clean:
    reg[r[3]] = reg.get(r[3], 0) + r[4]
rw = out.create_sheet("区域")
rw.append(["区域", "销售额"])
for k, v in sorted(reg.items(), key=lambda x: -x[1]):
    rw.append([k, v])
pie = PieChart()
pie.title = "区域占比"
pie.add_data(Reference(rw, min_col=2, min_row=1, max_row=rw.max_row), titles_from_data=True)
pie.set_categories(Reference(rw, min_col=1, min_row=2, max_row=rw.max_row))
cw.add_chart(pie, "H20")

cust = {}
for r in clean:
    cust[r[2]] = cust.get(r[2], 0) + r[4]
top = sorted(cust.items(), key=lambda x: -x[1])[:10]
tw = out.create_sheet("Top10")
tw.append(["客户", "销售额"])
for k, v in top:
    tw.append([k, v])
bar = BarChart()
bar.title = "Top10 客户"
bar.add_data(Reference(tw, min_col=2, min_row=1, max_row=tw.max_row), titles_from_data=True)
bar.set_categories(Reference(tw, min_col=1, min_row=2, max_row=tw.max_row))
cw.add_chart(bar, "H38")

note = out.create_sheet("清洗说明")
note.append(["规则", "说明"])
for row in [
    ("去重", "按整行去重"),
    ("空值", "金额或数量缺失则剔除"),
    ("日期", "统一为日期类型"),
    ("原始", "原始 sheet 未修改"),
    ("结论", f"清洗后 {len(clean)} 行；输出 3 张图。"),
]:
    note.append(list(row))
out.save("sales_clean.xlsx")
print("CLEAN_OK", len(clean), len(months), len(reg))
'''

ORGANIZE = r'''
import csv, pathlib, re, shutil

# Arena 的素材目录是 messy，产品里是「待整理文件」；产品要求归入该目录下的子目录
ROOT = pathlib.Path("messy") if pathlib.Path("messy").is_dir() else pathlib.Path("待整理文件")
OUT = pathlib.Path("sorted") if ROOT.name == "messy" else ROOT / "分类"
TYPE = {".jpg": "图片", ".jpeg": "图片", ".png": "图片",
        ".docx": "文档", ".pdf": "文档", ".txt": "文档",
        ".csv": "表格", ".xlsx": "表格"}
rows = []
for p in sorted(ROOT.iterdir()):
    if not p.is_file():
        continue
    folder = OUT / TYPE.get(p.suffix.lower(), "其他")
    folder.mkdir(parents=True, exist_ok=True)
    base = re.sub(r"[^\w\u4e00-\u9fa5]+", "_", p.stem).strip("_")[:24] or "未命名"
    target = folder / f"2026-03_{base}{p.suffix.lower()}"
    i = 1
    while target.exists():
        target = folder / f"2026-03_{base}_{i}{p.suffix.lower()}"
        i += 1
    shutil.move(str(p), str(target))
    rows.append([p.name, str(target), str(target.resolve())])
with open("index.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["原名", "新路径", "绝对路径"])
    w.writerows(rows)
print("ORGANIZED", len(rows))
'''

PPT_DECK = r'''
from openpyxl import load_workbook
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches

ws = load_workbook("budget.xlsx")["预算执行"]
dept = {}
for m, d, item, b, a in ws.iter_rows(min_row=2, values_only=True):
    dept[d] = dept.get(d, 0) + (a - b)
tops = sorted(dept.items(), key=lambda x: -x[1])

prs = Presentation()
s1 = prs.slides.add_slide(prs.slide_layouts[0])
s1.shapes.title.text = "2026 预算执行分析"
s1.placeholders[1].text = "自动生成 · 6 页"
s1.notes_slide.notes_text_frame.text = "封面：季度经营汇报。"

s2 = prs.slides.add_slide(prs.slide_layouts[5])
s2.shapes.title.text = "部门偏差"
cd = CategoryChartData()
cd.categories = [k for k, _ in tops]
cd.add_series("偏差", [v for _, v in tops])
s2.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(0.6), Inches(1.5), Inches(8.6), Inches(4.6), cd)
s2.notes_slide.notes_text_frame.text = "图表页：偏差最高的部门。"

titles = [
    ("总体结论", f"预算合计 {sum(r[3] for r in ws.iter_rows(min_row=2, values_only=True))}，偏差最高为 {tops[0][0]}。"),
    ("Top5 超支", "；".join(f"{k} {v}" for k, v in tops[:5])),
    ("管控建议", "设月度硬上限；差旅与外包按项目审批；偏差率超 15% 复盘。"),
    ("下一步", "按月跟踪；异常部门二次确认；下季度滚动预测。"),
]
for i, (title, text) in enumerate(titles, start=3):
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = title
    s.placeholders[1].text = text
    s.notes_slide.notes_text_frame.text = f"第 {i} 页：{title}。"

prs.save("预算汇报.pptx")
print("PPT_OK", len(prs.slides), len(tops))
'''

BUDGET = r'''
from openpyxl import load_workbook, Workbook
from openpyxl.chart import BarChart, Reference
from docx import Document

ws = load_workbook("budget.xlsx")["预算执行"]
raw = [[c.value for c in r] for r in ws.iter_rows(min_row=2) if r[0].value]
data = []
for m, dept, item, budget, actual in raw:
    var = actual - budget
    data.append([m, dept, item, budget, actual, var, (var / budget if budget else 0)])
data.sort(key=lambda r: r[5], reverse=True)

out = Workbook()
dw = out.active
dw.title = "偏差明细"
dw.append(["月份", "部门", "科目", "预算", "实际", "偏差", "偏差率"])
for r in data:
    dw.append(r)
for row in dw.iter_rows(min_row=2, min_col=7, max_col=7):
    row[0].number_format = "0.0%"

dept = {}
for r in data:
    dept[r[1]] = dept.get(r[1], 0) + r[5]
sw = out.create_sheet("部门汇总")
sw.append(["部门", "偏差合计"])
for k, v in sorted(dept.items(), key=lambda x: -x[1]):
    sw.append([k, v])
chart = BarChart()
chart.title = "部门偏差"
chart.add_data(Reference(sw, min_col=2, min_row=1, max_row=sw.max_row), titles_from_data=True)
chart.set_categories(Reference(sw, min_col=1, min_row=2, max_row=sw.max_row))
dw.add_chart(chart, "I2")

top = [r for r in data if r[5] > 0][:5]
doc = Document()
doc.add_heading("预算偏差分析", 0)
doc.add_heading("一、总体结论", level=1)
tb = sum(r[3] for r in data)
tv = sum(r[5] for r in data)
doc.add_paragraph(f"预算合计 {tb}，偏差合计 {tv}，偏差率 {tv / tb:.1%}。")
doc.add_heading("二、Top5 超支", level=1)
for r in top:
    doc.add_paragraph(f"{r[0]} {r[1]} {r[2]}：超支 {r[5]}（{r[6]:.1%}）")
doc.add_heading("三、管控建议", level=1)
doc.add_paragraph("超支 Top 部门设月度硬上限；差旅与外包按项目审批；偏差率超 15% 需说明原因并复盘。")
out.save("预算偏差分析.xlsx")
doc.save("预算偏差分析.docx")
print("BUDGET_OK", len(data), len(top))
'''
