"""Streamlit UI for MemoryMesh: Overview + 7 human-friendly workspace modules."""

from datetime import datetime, time
from typing import Any

import pandas as pd
import streamlit as st
from streamlit_agraph import Config, Edge, Node, agraph

from data.scenarios import SCENARIOS
from memorymesh._compat import parse_date
from memorymesh.config import DEFAULT_DB_PATH, SOURCE_TRUST
from memorymesh.conflicts import list_conflicts, resolve_conflict
from memorymesh.db import (
    get_all_decisions,
    get_all_entities,
    get_connection,
    init_db,
    reset,
)
from memorymesh.entities import merge_aliases
from memorymesh.evaluation import run_evaluation
from memorymesh.extractor import is_gemini_active
from memorymesh.graph import build_graph, impact_of_change
from memorymesh.pipeline import ingest
from memorymesh.retrieval import answer, query_memory
from memorymesh.temporal import get_history

st.set_page_config(page_title="MemoryMesh — Conflict-Aware AI Memory", layout="wide")

BADGE_COLORS: dict[str, str] = {
    "ADD": "#059669",
    "COEXIST": "#0d9488",
    "REPLACE": "#2563eb",
    "MODIFY": "#0284c7",
    "PLAN": "#d97706",
    "FLAG_CONFLICT": "#ea580c",
    "REJECT": "#dc2626",
}

SOURCE_LABELS: dict[str, str] = {
    "config_file": "Configuration File",
    "deploy_log": "Deploy Log",
    "architecture_doc": "Architecture Document",
    "engineer_note": "Engineer Note",
    "meeting_notes": "Meeting Notes",
    "chat_message": "Chat Message",
}

STATUS_LABELS: dict[str, str] = {
    "current": "Current",
    "historical": "Historical",
    "plan": "Uncertain / Planned",
    "conflict": "Needs Review",
    "rejected": "Rejected",
}

ACTION_LABELS: dict[str, str] = {
    "ADD": "Added",
    "REPLACE": "Replaced",
    "MODIFY": "Modified",
    "COEXIST": "Coexisted",
    "REJECT": "Rejected",
    "PLAN": "Planned",
    "FLAG_CONFLICT": "Needs Review",
}


def human_source(src: str | None) -> str:
    if not src:
        return "Unknown Source"
    return SOURCE_LABELS.get(src, src.replace("_", " ").title())


def human_status(status: str | None) -> str:
    if not status:
        return "Recorded"
    return STATUS_LABELS.get(status, status)


def human_action(action: str | None) -> str:
    if not action:
        return "Processed"
    return ACTION_LABELS.get(action, action)


def human_attr(attr: str | None) -> str:
    if not attr:
        return "Attribute"
    return attr.replace("_", " ").title()


def human_dt(ts: str | None) -> str:
    if not ts:
        return "Present"
    try:
        return parse_date(ts).strftime("%b %d, %Y %I:%M %p")
    except Exception:  # noqa: BLE001
        return ts


@st.cache_resource
def get_db():
    conn = get_connection(DEFAULT_DB_PATH)
    init_db(conn)
    return conn


def render_decision_badge(action: str) -> str:
    color = BADGE_COLORS.get(action, "#475569")
    label = human_action(action)
    return (
        f"<span style='background:{color};color:#fff;padding:2px 8px;"
        f"border-radius:4px;font-weight:600;font-size:12px;'>{label}</span>"
    )


conn = get_db()
gemini_enabled = is_gemini_active()

if "demo_index" not in st.session_state:
    st.session_state.demo_index = -1
if "last_demo_step" not in st.session_state:
    st.session_state.last_demo_step = None

with st.sidebar:
    st.title("MemoryMesh")
    st.caption("Conflict-Aware Long-Term AI Memory")
    page = st.radio(
        "Workspace",
        options=[
            "Overview",
            "1. Ingest",
            "2. Entity Timeline",
            "3. Ask Memory",
            "4. Memory Graph",
            "5. Conflicts",
            "6. Decision Log",
            "7. Evaluation",
        ],
    )

    st.divider()
    st.subheader("Interactive Demo")
    use_llm = st.checkbox("Use AI fact extraction when configured", value=gemini_enabled)

    if st.button("Run Python 3.10 -> 3.12 Demo", type="primary", use_container_width=True):
        reset(conn)
        ingest(conn, "Server A uses Python 3.10", "config_file", "2026-01-10T09:00:00", use_llm=False)
        ingest(conn, "Server A migrated to Python 3.12", "deploy_log", "2026-06-10T10:00:00", use_llm=False)
        st.session_state.demo_index = -1
        st.rerun()

    if st.button("Step Through Full Scenario Suite", use_container_width=True):
        st.session_state.demo_index = 0
        st.session_state.last_demo_step = None

    if 0 <= st.session_state.demo_index < len(SCENARIOS):
        current_sc = SCENARIOS[st.session_state.demo_index]
        st.markdown(f"**Step {current_sc['id']}/{len(SCENARIOS)}:** {current_sc['title']}")
        for s in current_sc["steps"]:
            st.caption(f"{human_source(s['source'])} · {s['raw_input']}")

        if st.button("Execute Next Step", use_container_width=True):
            step_outputs: list[dict[str, Any]] = []
            for s in current_sc["steps"]:
                decs = ingest(
                    conn=conn,
                    raw_input=s["raw_input"],
                    source=s["source"],
                    timestamp=s["timestamp"],
                    input_type=s.get("input_type", "text"),
                    use_llm=use_llm,
                )
                for d in decs:
                    step_outputs.append(
                        {
                            "actual": d.action,
                            "rule_id": d.rule_id,
                            "reason": d.reason,
                            "warnings": d.warnings,
                        }
                    )
            st.session_state.last_demo_step = step_outputs
            st.session_state.demo_index += 1
            st.rerun()
    elif st.session_state.demo_index >= len(SCENARIOS):
        st.success(f"All {len(SCENARIOS)} demo scenarios completed.")

    if st.session_state.last_demo_step:
        for item in st.session_state.last_demo_step:
            st.markdown(
                f"{render_decision_badge(item['actual'])} — {item['reason']}",
                unsafe_allow_html=True,
            )
            for w in item["warnings"]:
                st.warning(w)

    st.divider()
    if st.button("Reset Memory", use_container_width=True):
        reset(conn)
        st.session_state.demo_index = -1
        st.session_state.last_demo_step = None
        st.rerun()

# Overview Page
if page == "Overview":
    st.header("System Overview")
    st.write(
        "MemoryMesh tracks how facts evolve over time, deciding whether new information should "
        "**Replace**, **Modify**, **Coexist**, or be **Rejected** while preserving history."
    )
    total_mem = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    active_mem = conn.execute("SELECT COUNT(*) FROM memories WHERE status = 'current'").fetchone()[0]
    hist_mem = conn.execute("SELECT COUNT(*) FROM memories WHERE status = 'historical'").fetchone()[0]
    total_ent = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    open_conf = conn.execute("SELECT COUNT(*) FROM conflicts WHERE status = 'open'").fetchone()[0]
    resolved_conf = conn.execute("SELECT COUNT(*) FROM conflicts WHERE status = 'resolved'").fetchone()[0]

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Total Memories", total_mem)
    c2.metric("Active Memories", active_mem)
    c3.metric("Historical Memories", hist_mem)
    c4.metric("Tracked Entities", total_ent)
    c5.metric("Conflicts (Resolved)", f"{open_conf + resolved_conf} ({resolved_conf})")

    recent = get_all_decisions(conn, limit=8)
    st.subheader("Recent Memory Activity")
    if not recent:
        st.info("No activity yet. Run the Python 3.10 -> 3.12 Demo or ingest information.")
    else:
        rows = [
            {
                "Date": human_dt(r["timestamp"]),
                "Entity": r.get("entity_name") or "Unstructured Input",
                "Decision": human_action(r["action"]),
                "Value": r.get("value") or "—",
                "Information Source": human_source(r.get("source")),
                "Reason": r["reason"],
            }
            for r in recent
        ]
        st.dataframe(pd.DataFrame(rows), use_container_width=True)

# Page 1: Ingest
elif page == "1. Ingest":
    st.header("Ingest New Information")
    FORMAT_PLACEHOLDERS = {
        "text": "e.g., Server A migrated to Python 3.12",
        "log": "e.g., 2026-12-04 10:30:00 INFO Server-A migrated Python from 3.10 to 3.12",
        "json": 'e.g., {"server": "Server A", "environment": "production", "runtime": {"language": "Python", "version": "3.12"}}',
        "csv": "server,environment,language,version\nServer A,production,Python,3.12\nServer B,staging,Node.js,22",
    }
    input_type = st.selectbox("Input Format", options=["text", "log", "json", "csv"])
    if input_type == "log":
        st.caption("One log line per row: YYYY-MM-DD HH:MM:SS LEVEL message (also supports legacy <date> deploy <entity> key=value).")
    with st.form("ingest_form"):
        raw_input = st.text_area(
            "Information Statement or Record",
            placeholder=FORMAT_PLACEHOLDERS[input_type],
            height=130 if input_type in ("json", "csv") else 110,
        )
        col1, col2, col3 = st.columns(3)
        with col1:
            source_options = {
                f"{human_source(src)} ({int(trust * 100)}% reliability)": src
                for src, trust in SOURCE_TRUST.items()
            }
            selected_source_label = st.selectbox("Information Source", options=list(source_options.keys()))
            source = source_options[selected_source_label]
        with col2:
            picked_date = st.date_input("Effective Date", value=datetime(2026, 6, 10).date())
        with col3:
            picked_time = st.time_input("Effective Time", value=time(12, 0))

        submitted = st.form_submit_button("Analyze & Store", type="primary")

    if submitted and not raw_input.strip():
        st.warning("Please enter an input statement, deployment log, JSON config, or CSV rows.")
    elif submitted and raw_input.strip():
        ts = datetime.combine(picked_date, picked_time).isoformat()
        decisions = ingest(
            conn=conn,
            raw_input=raw_input.strip(),
            source=source,
            timestamp=ts,
            input_type=input_type,
            use_llm=use_llm,
        )
        for dec in decisions:
            ef = dec.extracted_fact or {}
            st.markdown(
                f"{render_decision_badge(dec.action)} &nbsp; {dec.reason}",
                unsafe_allow_html=True,
            )
            c1, c2, c3 = st.columns(3)
            c1.metric("Identified Entity", ef.get("entity") or "None")
            c2.metric("Extracted Value", f"{human_attr(ef.get('attribute'))}: {ef.get('value') or 'None'}")
            c3.metric("Previous Value", dec.previous_value or "No prior record")
            for warning in dec.warnings:
                st.warning(warning)
            with st.expander("Advanced Technical Details"):
                st.write(f"Rule: `{dec.rule_id}` · Extractor: `{dec.extractor}` · Affected IDs: {dec.affected_memory_ids}")

    with st.expander("Link Entity Aliases"):
        with st.form("alias_merge_form"):
            c1, c2 = st.columns(2)
            with c1:
                alias_name = st.text_input("Alternate name (e.g., srv-a)")
            with c2:
                target_name = st.text_input("Primary entity (e.g., Server A)")
            if st.form_submit_button("Combine Alias") and alias_name.strip() and target_name.strip():
                merge_aliases(conn, alias_name.strip(), target_name.strip())
                st.success(f"Linked '{alias_name}' to '{target_name}'.")

# Page 2: Entity Timeline
elif page == "2. Entity Timeline":
    st.header("Entity Timeline")
    entities = get_all_entities(conn)
    if not entities:
        st.info("No entities stored yet. Use Ingest or run the demo.")
    else:
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            selected_entity = st.selectbox("Entity", options=[e["canonical_name"] for e in entities])
        attr_rows = conn.execute(
            """
            SELECT DISTINCT m.attribute
            FROM memories m
            JOIN entities e ON m.entity_id = e.id
            WHERE e.canonical_name = ?
            ORDER BY m.attribute
            """,
            (selected_entity,),
        ).fetchall()
        attrs = [r["attribute"] for r in attr_rows]
        with c2:
            selected_attr = st.selectbox(
                "Property",
                options=attrs,
                format_func=human_attr,
            ) if attrs else None
        with c3:
            scope = st.selectbox("Environment", options=["global", "prod", "staging", "dev"])
        with c4:
            as_of_date = st.text_input("Point-in-Time Date (optional)", placeholder="2026-03-15")

        if selected_attr:
            current_rows = query_memory(
                conn,
                entity=selected_entity,
                attribute=selected_attr,
                scope=scope,
                as_of=as_of_date.strip() or None,
            )
            st.subheader("Active / Point-in-Time Answer")
            if current_rows:
                for row in current_rows:
                    st.markdown(
                        f"**Value:** {row['value']} · **Source:** {human_source(row['source'])} · "
                        f"**Confidence:** {int(row['confidence'] * 100)}% · **Source Reliability:** {int(row['source_trust'] * 100)}%"
                    )
            else:
                st.caption("No matching active record for this environment/date.")

            st.subheader("Chronological Timeline")
            hist = get_history(conn, entity=selected_entity, attribute=selected_attr)
            if hist:
                table_rows = [
                    {
                        "Value": h["value"],
                        "Status": human_status(h["status"]),
                        "Environment": h["scope"],
                        "Information Source": human_source(h["source"]),
                        "Source Reliability": f"{int(h['source_trust'] * 100)}%",
                        "Confidence": f"{int(h['confidence'] * 100)}%",
                        "Valid From": human_dt(h["valid_from"]),
                        "Valid Until": human_dt(h["valid_to"]),
                        "Recorded On": human_dt(h["recorded_at"]),
                    }
                    for h in hist
                ]
                st.dataframe(pd.DataFrame(table_rows), use_container_width=True)
                for h in hist:
                    with st.expander(f"Decision Reasoning: {h['value']} ({human_status(h['status'])})"):
                        st.write(h.get("reason") or "Recorded as baseline memory.")
                        st.caption(f"Technical Details — Record #{h['id']} · Rule `{h.get('rule_id') or 'N/A'}`")

# Page 3: Ask Memory
elif page == "3. Ask Memory":
    st.header("Ask Memory")
    question = st.text_input(
        "Question",
        placeholder="e.g., Which Python version does Server A currently use?",
    )
    scope = st.selectbox("Environment", options=["global", "prod", "staging"])
    include_plans = st.checkbox("Include uncertain or planned future changes", value=False)
    if st.button("Ask", type="primary") and question.strip():
        res = answer(
            conn,
            question=question.strip(),
            scope=scope,
            include_plans=include_plans,
            use_llm=use_llm,
        )
        msg = res.get("narrative") or res["summary"]
        if res["status"] == "conflict":
            st.error(msg)
        elif res["status"] == "not_found":
            st.warning(msg)
        else:
            st.success(msg)

        if res["answers"]:
            clean_answers = [
                {
                    "Value": a.get("display_value") or a["value"],
                    "Information Source": a.get("source_label") or human_source(a["source"]),
                    "Confidence": f"{int(a['confidence'] * 100)}%",
                    "Source Reliability": f"{int(a['source_trust'] * 100)}%",
                    "Valid From": human_dt(a["valid_from"]),
                    "Valid Until": human_dt(a["valid_to"]),
                }
                for a in res["answers"]
            ]
            st.dataframe(pd.DataFrame(clean_answers), use_container_width=True)
        if res["dependents"]:
            st.warning(f"Affected downstream systems: {', '.join(res['dependents'])}")

# Page 4: Memory Graph
elif page == "4. Memory Graph":
    st.header("Memory & Dependency Graph")
    graph = build_graph(conn)
    if graph.number_of_nodes() == 0:
        st.info("Graph is empty. Ingest entities or dependencies first.")
    else:
        highlight_entity = st.selectbox(
            "Inspect Downstream Impact",
            options=["(None)"] + [str(n) for n in graph.nodes],
        )
        impacted = (
            set(impact_of_change(conn, highlight_entity))
            if highlight_entity != "(None)"
            else set()
        )
        if highlight_entity != "(None)":
            st.info(
                f"Impact radius for **{highlight_entity}**: "
                + (", ".join(sorted(impacted)) if impacted else "No downstream dependents")
            )

        nodes = []
        for n in graph.nodes:
            name = str(n)
            color = "#0f172a" if name == highlight_entity else ("#d97706" if name in impacted else "#2563eb")
            nodes.append(Node(id=name, label=name, size=24, color=color))
        edges = [
            Edge(
                source=str(u),
                target=str(v),
                label=d.get("relation", "depends_on").replace("_", " "),
            )
            for u, v, d in graph.edges(data=True)
        ]
        config = Config(width=950, height=420, directed=True, physics=True, hierarchical=False)
        agraph(nodes=nodes, edges=edges, config=config)

# Page 5: Conflicts
elif page == "5. Conflicts":
    st.header("Conflicts & Resolution")
    open_conflicts = list_conflicts(conn, status="open")
    if not open_conflicts:
        st.success("No open conflicts awaiting review.")
    else:
        for c in open_conflicts:
            st.subheader(f"{c['entity_name']} — {human_attr(c['attribute'])} ({c['scope']})")
            col_a, col_b = st.columns(2)
            with col_a:
                ma = c["memory_a"]
                st.write("**Existing Memory**")
                st.write(f"Value: **{ma['value']}**")
                st.write(f"Source: {human_source(ma['source'])} ({int(ma['source_trust'] * 100)}% reliability)")
                st.write(f"Confidence: {int(ma['confidence'] * 100)}% · Valid From: {human_dt(ma['valid_from'])}")
                if st.button(f"Keep Existing ({ma['value']})", key=f"res_a_{c['id']}"):
                    resolve_conflict(conn, c["id"], "A")
                    st.rerun()
            with col_b:
                mb = c["memory_b"]
                st.write("**Incoming Memory**")
                st.write(f"Value: **{mb['value']}**")
                st.write(f"Source: {human_source(mb['source'])} ({int(mb['source_trust'] * 100)}% reliability)")
                st.write(f"Confidence: {int(mb['confidence'] * 100)}% · Valid From: {human_dt(mb['valid_from'])}")
                if st.button(f"Accept Incoming ({mb['value']})", key=f"res_b_{c['id']}"):
                    resolve_conflict(conn, c["id"], "B")
                    st.rerun()
            if st.button(
                "Keep Both Valid in Separate Environments",
                key=f"res_both_{c['id']}",
            ):
                resolve_conflict(conn, c["id"], "both_valid_different_scopes", scope_a="prod", scope_b="staging")
                st.rerun()

# Page 6: Decision Log
elif page == "6. Decision Log":
    st.header("Decision Audit Log")
    rows = get_all_decisions(conn)
    if not rows:
        st.info("No decisions logged yet.")
    else:
        display_rows = [
            {
                "Decision Date": human_dt(r["timestamp"]),
                "Related Entity": r.get("entity_name") or "Unstructured Input",
                "Property": human_attr(r.get("attribute")) if r.get("attribute") else "—",
                "New Value": r.get("value") or "—",
                "Decision Made": human_action(r["action"]),
                "Information Source": human_source(r.get("source")) if r.get("source") else "—",
                "Resulting Status": human_status(r.get("status")) if r.get("status") else "—",
                "Reason": r["reason"],
            }
            for r in rows
        ]
        df = pd.DataFrame(display_rows)
        st.dataframe(df, use_container_width=True)
        st.download_button(
            "Export CSV",
            data=df.to_csv(index=False).encode("utf-8"),
            file_name="memorymesh_audit_log.csv",
            mime="text/csv",
        )

# Page 7: Evaluation
elif page == "7. Evaluation":
    st.header("Evaluation Suite")
    if st.button("Run Evaluation Suite", type="primary"):
        report = run_evaluation(use_llm=use_llm)
        c1, c2, c3 = st.columns(3)
        c1.metric("Scenarios Passed", f"{report['passed']} / {report['total']}")
        c2.metric("Pass Rate", f"{report['pass_rate']}%")
        c3.metric("Historical Preservation", f"{report['metrics']['historical_preservation']}%")

        rows = []
        for sc in report["scenarios"]:
            for step in sc["steps"]:
                rows.append(
                    {
                        "Scenario": sc["title"],
                        "Input": step["raw_input"],
                        "Expected": human_action(step["expected_action"]),
                        "Actual": human_action(step["actual_action"]),
                        "Result": "PASS" if step["passed"] else "FAIL",
                    }
                )
        st.dataframe(pd.DataFrame(rows), use_container_width=True)
        if report.get("input_formats", {}).get("category_list"):
            st.subheader("Input Format Pipeline Benchmark (4 Categories)")
            fmt_rows = [
                {
                    "Input Format": c["label"],
                    "Passed": f"{c['passed_cases']} / {c['total_cases']}",
                    "Parsing Accuracy": f"{c['parsing_accuracy']}%",
                    "Extraction Accuracy": f"{c['extraction_accuracy']}%",
                    "Schema Validity": f"{c['schema_validity']}%",
                    "Avg Processing (ms)": c["avg_processing_ms"],
                    "Error Rate": f"{c['error_rate']}%",
                }
                for c in report["input_formats"]["category_list"]
            ]
            st.dataframe(pd.DataFrame(fmt_rows), use_container_width=True)
        with st.expander("Technical Metrics & End-of-Demo Checks"):
            st.json(report["metrics"])
            st.json(report["demo_checks"])
