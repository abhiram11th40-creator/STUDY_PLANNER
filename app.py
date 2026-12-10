import json
import math
import re
from datetime import date, timedelta

import pandas as pd
import streamlit as st
from docx import Document
from pypdf import PdfReader

st.set_page_config(page_title="AI Study Planner", page_icon="📄")
st.title("📄 AI Study Planner")
st.caption("Upload your syllabus or notes (PDF or Word) and get a day-by-day study plan.")


# ---------------- Step 1: read the file ----------------
def read_pdf(file):
    reader = PdfReader(file)
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def read_docx(file):
    doc = Document(file)
    lines = [p.text for p in doc.paragraphs]
    for table in doc.tables:  # syllabi are often written in tables
        for row in table.rows:
            lines.extend(dict.fromkeys(c.text for c in row.cells))  # skip merged-cell repeats
    return "\n".join(lines)


# ---------------- Step 2: find topics (offline NLP) ----------------
HEADING = re.compile(
    r"^(unit|chapter|module|topic|section|part)\b|^\d+(\.\d+)*[.)]?\s+[A-Z]", re.I
)


def extract_topics(text):
    """Split the text into topics using headings; weight = amount of content."""
    topics, current = [], None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if len(line) < 80 and HEADING.match(line):
            current = {"topic": line, "words": 0}
            topics.append(current)
        elif current:
            current["words"] += len(line.split())
    if len(topics) < 2:  # no headings found: split into equal parts
        words = text.split()
        n = min(8, max(2, len(words) // 300))
        size = math.ceil(len(words) / n) or 1
        topics = [{"topic": f"Part {i + 1}", "words": size} for i in range(n)]
    return topics


# ---------------- Step 3a: offline planner (no API key needed) ----------------
def plan_offline(topics, start, exam, hours_per_day, weak_keywords):
    days = (exam - start).days + 1
    study_days = max(days - 1, 1)  # last day is kept for revision

    weights = []
    for t in topics:
        w = t["words"] + 20
        if any(k and k in t["topic"].lower() for k in weak_keywords):
            w *= 1.5  # give hard topics more time
        weights.append(w)

    total_hours = study_days * hours_per_day
    queue = [[t, total_hours * w / sum(weights)] for t, w in zip(topics, weights)]
    max_w = max(weights)

    schedule = []
    for d in range(study_days):
        room, tasks = hours_per_day, []
        while room > 0.01 and queue:
            t, h = queue[0]
            use = min(room, h)
            tasks.append({"topic": t["topic"], "hours": round(use, 1),
                          "activity": "Study and make short notes"})
            room -= use
            queue[0][1] -= use
            if queue[0][1] <= 0.01:
                queue.pop(0)
        schedule.append({"date": str(start + timedelta(days=d)), "tasks": tasks})

    if days > 1:
        schedule.append({"date": str(exam), "tasks": [
            {"topic": "All topics", "hours": hours_per_day,
             "activity": "Quick revision and practice questions"}]})

    ranked = sorted(zip(topics, weights), key=lambda x: -x[1])
    priorities = []
    for t, w in ranked:
        level = "high" if w >= 0.66 * max_w else "medium" if w >= 0.33 * max_w else "low"
        priorities.append({"topic": t["topic"], "priority": level,
                           "why": "Large or flagged as hard" if level == "high"
                           else "Moderate content"})
    return {"summary": f"{len(topics)} topics found, {days} days available.",
            "topics": priorities, "schedule": schedule,
            "tips": ["Revise each topic again after 2 days.",
                     "Practise past questions in the last 3 days."]}


# ---------------- Step 3b: AI planner (Claude API) ----------------
def plan_ai(text, start, exam, hours_per_day, weak, api_key):
    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    days = (exam - start).days + 1
    prompt = (
        "You are a study coach. From the syllabus/notes below, identify topics, "
        "rank them by priority, and make a day-by-day study plan.\n"
        f"Start: {start}. Exam: {exam} ({days} days). Hours per day: {hours_per_day}.\n"
        f"Topics the student finds hard: {weak or 'none given'}.\n"
        "Put harder topics earlier, include revision days, never exceed the daily hours. "
        "If more than 30 days, plan one entry per 2-3 days.\n"
        'Return ONLY JSON: {"summary":str,"topics":[{"topic":str,'
        '"priority":"high|medium|low","why":str}],"schedule":[{"date":"YYYY-MM-DD",'
        '"tasks":[{"topic":str,"hours":number,"activity":str}]}],"tips":[str]}\n\n'
        "MATERIAL:\n" + text[:30000]
    )
    msg = client.messages.create(
        model="claude-sonnet-5-5",
        max_tokens=4000,
        messages=[{"role": "user", "content": prompt}],
    )
    reply = "".join(b.text for b in msg.content if b.type == "text")
    raw = re.sub(r"```json|```", "", reply).strip()
    return json.loads(raw)


# ---------------- UI ----------------
with st.sidebar:
    st.header("Settings")
    start = st.date_input("Start date", date.today())
    exam = st.date_input("Exam date", date.today() + timedelta(days=14))
    hours_per_day = st.slider("Study hours per day", 1.0, 12.0, 4.0, 0.5)
    weak = st.text_input("Hard topics (comma separated, optional)")
    api_key = st.text_input("Claude API key (optional)", type="password",
                            help="Leave empty to use the offline planner.")

uploaded = st.file_uploader("Upload syllabus / notes (PDF or Word)", type=["pdf", "docx"])
pasted = st.text_area("...or paste the topics here", height=100)

if st.button("Analyse and plan 🚀"):
    text = ""
    if uploaded:
        try:
            if uploaded.name.lower().endswith(".docx"):
                text = read_docx(uploaded)
            else:
                text = read_pdf(uploaded)
        except Exception as e:
            st.error(f"Could not read the file ({e}).")
    text = (text + "\n" + pasted).strip()

    if len(text) < 20:
        st.error("Upload a PDF or Word file with readable text, or paste your topics.")
    elif exam < start:
        st.error("Exam date must be after the start date.")
    else:
        weak_list = [w.strip().lower() for w in weak.split(",") if w.strip()]
        with st.spinner("Analysing..."):
            try:
                if api_key:
                    result = plan_ai(text, start, exam, hours_per_day, weak, api_key)
                else:
                    result = plan_offline(extract_topics(text), start, exam,
                                          hours_per_day, weak_list)
            except Exception as e:
                st.error(f"AI mode failed ({e}). Using offline planner instead.")
                result = plan_offline(extract_topics(text), start, exam,
                                      hours_per_day, weak_list)

        st.success(result["summary"])

        st.subheader("Topic priorities")
        st.dataframe(pd.DataFrame(result["topics"]), use_container_width=True)

        st.subheader("Study schedule")
        rows = []
        for day in result["schedule"]:
            with st.expander(day["date"]):
                for t in day["tasks"]:
                    st.write(f"**{t['topic']}** ({t['hours']}h): {t['activity']}")
                    rows.append({"Date": day["date"], "Topic": t["topic"],
                                 "Hours": t["hours"], "Activity": t["activity"]})

        st.subheader("Tips")
        for tip in result.get("tips", []):
            st.write("- " + tip)

        st.download_button("Download plan (CSV)",
                           pd.DataFrame(rows).to_csv(index=False),
                           "study_plan.csv", "text/csv")
    
